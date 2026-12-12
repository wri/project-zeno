# Area uploads: CSV, zipped shapefile & GeoJSON

`POST /api/custom_areas/upload` creates custom areas from an uploaded CSV,
zipped shapefile or GeoJSON file, one area per feature. Every format follows
one set of rules (see [The shared rules](#the-shared-rules)). Uploaded areas
are ordinary `custom_areas` rows (`source='custom'`): they are owner-scoped in
search, work with the existing rename/delete endpoints, and are mirrored into
`aois` like drawn areas. Rows from one upload share a generated
`upload_batch_id` (null on drawn areas).

## Design

The AOI architecture plan originally sketched uploads as a new `upload`
source written directly into `aois`. Uploads were implemented as custom areas
instead:

- The existing custom-area CRUD endpoints and frontend list apply unchanged.
- Owner scoping in `search_aois` tests the literal `'custom'` in four places
  (`src/shared/geocoding_helpers.py`); a second user-owned source would have
  to update all four or leak uploaded areas across users.
- The agent, analytics, thumbnail and mosaic paths already handle
  `custom`/`custom-area` and need no new branches.

Costs: two nullable columns on `custom_areas` (migration `e7c1f4a92b58`:
`properties jsonb`, `upload_batch_id uuid`), and geometry stored twice
(GeoJSON in `custom_areas.geometries`, normalized MultiPolygon in the `aois`
mirror), as for drawn areas.

The write is a single transaction: parse and validate the file, insert n
`custom_areas` rows, mirror all n into `aois` with owner links in one
statement (`upsert_custom_aoi(session, area_ids=...)`), commit. The mirror
projects `custom_areas.properties` into `aois.properties`.

### One ruleset, two stages

`src/api/services/area_upload.py` parses a file in two stages:

1. A **reader** per format (`read_csv`, `read_shapefile_zip`,
   `read_geojson`) only decodes the file into `RawFeature`s: the feature's
   position in the file (from 1), its attributes, and a WGS84 shapely
   geometry, or the reason the geometry, or the whole feature, could not be
   read. Readers keep the checks that concern the file as a whole (encoding,
   JSON, the `geom` column, the `.prj`, the unzipped size, an empty file),
   and stop one feature past the cap, so the rest of an oversized file is
   never parsed.
2. **`validate_features`** applies every per-feature rule (names,
   attributes, repair, the geometry checks, the area ceiling and the feature
   cap) the same way for every format, and returns `ParsedFeature`s.

`FORMATS` lists each accepted format: its label, extensions, a one-line note,
and `parse` (the reader, then `validate_features`). The upload picks its
parser from this table and the requirements endpoint lists the same table, so
the two cannot drift apart. A new format needs a reader and one `FORMATS`
entry; the rules come with it.

The rules cover file uploads only. Drawn areas, created one at a time through
`POST /api/custom_areas` (`CustomAreaCreate`), do not go through
`validate_features`: they get no repair, no area ceiling and no 2D
conversion.

## Endpoints

### Upload

Multipart form, single field `file`, authentication required. The filename
extension selects the format from `FORMATS`: `.csv`, `.zip`, or
`.geojson`/`.json`; anything else returns 415. A file named only `.csv`, with
nothing before the dot, has no extension and is a 415 too.

```sh
curl -X POST https://…/api/custom_areas/upload \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@my_areas.csv"     # or my_areas.zip, my_areas.geojson
```

Response — no geometries; refetch the paginated list for full rows:

```json
{
  "upload_batch_id": "0d9c1f4e-…",
  "areas": [
    {"id": "7be2c1aa-…", "name": "Upland North", "repaired": false, "area_km2": 121.25},
    {"id": "91d40f2b-…", "name": "plots 2", "repaired": true, "area_km2": 60.63}
  ]
}
```

- `repaired`: the file's shape was invalid, and the stored shape is the
  repaired one.
- `area_km2`: the stored shape's geodesic area, the same value the `aois`
  mirror holds in `area_km2`.

### Requirements

`GET /api/custom_areas/upload/requirements` returns the rules the upload
enforces, so the frontend can show them without copying them. It needs no
sign-in and is sent with `Cache-Control: public, max-age=3600`. Every value
comes from the constants the upload checks; only the format notes are
written by hand.

```json
{
  "formats": [
    {"label": "CSV", "extensions": [".csv"], "note": "UTF-8, with WKT shapes in a geom column. …"},
    {"label": "Zipped shapefile", "extensions": [".zip"], "note": "A .zip holding the shapefile and its .prj. …"},
    {"label": "GeoJSON", "extensions": [".geojson", ".json"], "note": "A FeatureCollection or a single Feature. …"}
  ],
  "max_file_bytes": 10485760,
  "max_uncompressed_bytes": 209715200,
  "max_areas": 500,
  "max_area_km2": 10000.0,
  "min_area_km2": null,
  "buffer": null,
  "name_fallback": "<file name> <n>"
}
```

Each format appears once, with all its extensions. `min_area_km2` is null
because there is no minimum. `buffer` stays null until buffering lands
(PZB-1620).

## File contracts

**CSV** — UTF-8 with a header row. Columns are matched case-insensitively:

- `geom` (required) — WKT `POLYGON` or `MULTIPOLYGON` in WGS84 lon/lat
  degrees. Coordinates outside ±180/±90 are rejected (catches projected
  coordinates). A single WKT value is bounded only by the file size cap, so a
  dense boundary of many thousands of vertices is fine.
- `name` (optional) — see [Names](#names).

All other columns are stored per row in `properties`, as strings.

```csv
name,geom,region
Upland North,"POLYGON ((30 10, 30 11, 31 11, 31 10, 30 10))",Kivu
```

**Zipped shapefile** — one zip containing the sidecar set (`.shp`, `.shx`,
`.dbf`, `.prj`). The `.prj` is required; without it the upload is rejected.
Any declared CRS is accepted and reprojected to WGS84 with a real coordinate
transform (not a SRID relabel). A CRS with no path to WGS84 — an engineering
or local CRS, or one needing a PROJ grid that is not installed — is rejected
with a 422 rather than a 500. Reprojected coordinates are allowed 1e-6 degrees
of slack past ±180/±90, which covers the transform's own float drift; the CSV
path takes the user's numbers as given and gets none. A `name` attribute is
optional, matched case-insensitively (`NAME` works). A shapefile cannot hold
both `name` and `NAME`: its field names ignore case, so GDAL renames the
second one `NAME_1`, which is stored as an ordinary attribute. Geometries must
be `Polygon` or `MultiPolygon`. All other attributes are stored in
`properties`, coerced to JSON: `NaN`/`NaT`/±infinity/null → `null`, dates
and timestamps → ISO-8601 strings, numbers → numbers, everything else → its
string form.

The zip must hold exactly one shapefile. Before GDAL opens anything,
`_inspect_shapefile_zip` checks the zip's own listing:

- Its contents must expand to no more than 200 MB (`MAX_UNCOMPRESSED_BYTES`).
- It must hold exactly one `.shp`, in any folder. macOS adds `__MACOSX/` and
  `._*` entries when it zips a folder; those are ignored. No `.shp` is
  `could not read the shapefile: zip contains no .shp file`; more than one is
  `zip contains multiple shapefiles; upload one shapefile per zip`.
- The `.shp` path must not be absolute, contain `..`, or contain `!`.
- The `.shp` must start with the ESRI Shapefile file code (`00 00 27 0a`), or
  the upload gets `could not read the shapefile: invalid .shp header`.

GDAL then opens only that member (`zip://<file>!<member>`), and reads at most
501 features, one past the cap. This matters because GDAL opens whatever it is
given: a `.vrt` file, even one renamed to `.shp`, can point GDAL at other files
or URLs on the server.

**GeoJSON** — a `FeatureCollection`, or one `Feature`, in UTF-8. A bare
geometry, with no `Feature` around it, is still rejected (see Out of scope).
The coordinates must be WGS84 lon/lat, as RFC 7946 requires. The CSV bounds
check applies, with no slack. A legacy `crs` member is accepted only if it
names WGS84 (`urn:ogc:def:crs:OGC:1.3:CRS84`, `urn:ogc:def:crs:EPSG::4326`,
and similar); any other `crs` is rejected with a 422. Each feature needs a
`Polygon` or `MultiPolygon` geometry; a `name` property is optional.

All other properties are stored in `properties` without change, so numbers,
booleans, lists and objects keep their JSON types.

```json
{"type": "FeatureCollection", "features": [
  {"type": "Feature",
   "properties": {"name": "Upland North", "region": "Kivu"},
   "geometry": {"type": "Polygon",
                "coordinates": [[[30, 10], [30, 11], [31, 11], [31, 10], [30, 10]]]}}
]}
```

## The shared rules

`validate_features` applies these to every feature of every format.

### Names

- The name comes from the `name` column, attribute or property, matched
  case-insensitively. It is trimmed and cut to 100 characters
  (`MAX_NAME_LENGTH`); a name that isn't text, such as a number, is kept as
  text.
- A missing or blank name becomes the file name without its extension, plus
  the feature's position in the file: `plots 3` for the third feature of
  `plots.csv`. A file name that is blank once its extension is gone gives
  `area 3`. A long file name is cut, never the number, so these names stay
  distinct.
- Two keys that both match `name` (`name` and `NAME`) are an error. In a CSV
  every row shares the header, so the file is refused once, `duplicate
  column: name`, before any row is read. In GeoJSON the keys can differ from
  feature to feature, so it is an error for that feature, `duplicate
  property: name`. A shapefile can't hold both.

### Attributes and `_gnw`

Every other column, attribute or property is stored in the area's
`properties`, typed as each file contract above describes. Each uploaded area
also gets a reserved `_gnw` object, written by GNW and not by the user:

```json
"_gnw": {"filename": "plots.csv", "feature_index": 3, "source_geometry_type": "Polygon", "repaired": false}
```

- `source_geometry_type` is the type in the file, before repair: a bow tie
  is stored as a `MultiPolygon` but recorded as `Polygon`.
- A user attribute already called `_gnw` is kept as `_gnw_user`, or
  `_gnw_user_2` and so on if that name is taken, so no user value is lost.
- Because of `_gnw`, an uploaded area's `properties` is never null. Drawn
  areas have no `_gnw`.
- The list, detail and rename endpoints return `_gnw` with the rest of
  `properties`, and the `aois` mirror copies it into `aois.properties`. The
  frontend should leave it out when it lists the user's own attributes.

### Geometry and repair

Each feature's geometry goes through these steps, in order:

1. **A `NaN` or infinite coordinate is refused**: `coordinates must be
   finite numbers`. Python's JSON reader accepts the `NaN` and `Infinity`
   literals, and WKT accepts `NaN` and `Inf`. This comes before the repair,
   because the repair drops a vertex that is not finite: a square with one
   such corner would be stored as a triangle of half the area.
2. **The type, emptiness and coordinate bounds are checked**, before repair,
   so an out-of-range degenerate spike cannot be stripped away and accepted.
3. **A part spanning more than 180° of longitude is refused**: `shape spans
   more than 180° of longitude; if it crosses the 180° meridian, split it
   there into parts on either side`. A shape drawn across the meridian, from
   179.9° to -179.9° say, has edges that go the short way on the globe, so its
   geodesic area is small and passes the ceiling. But its stored lon/lat
   coordinates make a band across the whole world, and analysis and the map
   use them as they are. The check is per part, so a MultiPolygon already
   split at the meridian, as RFC 7946 asks, is accepted. Running it before
   repair stops a self-crossing meridian shape from being split into two
   sub-180° halves, and re-checking after repair catches touching parts that
   merge past 180°.
4. **3D coordinates are dropped**; shapes are stored in 2D.
5. **An invalid polygon is repaired**, such as a self-crossing bow tie, with
   `shapely.make_valid(method="structure", keep_collapsed=False)`. This
   method always returns polygons, and fills an area the outline covers twice
   rather than cutting it out as a hole. Parts that collapse to lines or
   points are dropped. If nothing is left (all the points on one line, say),
   the feature is an error: `geometry is invalid and could not be repaired`.
6. **The area ceiling is checked** (below).

The repaired shape is what `custom_areas.geometries` stores, so analysis
(`custom_aoi_payload`) receives the repaired shape too.

The `aois` mirror (`CUSTOM_AREA_GEOM_SQL` in `src/shared/aoi_geometry.py`)
also calls PostGIS `ST_MakeValid`, with its default method, which treats an
area covered twice the other way. The difference is deliberate and harmless:
the mirror only ever receives shapes this step has already made valid. Don't
"align" the two.

A polygon ring whose last point is not its first is an error, `boundary is
not closed`; it is never closed silently. For GeoJSON the reader checks the
file's own coordinates, because shapely's `shape()` would close the ring
without a word. The CSV WKT parser refuses an open ring itself. Shapefiles
always close their rings.

### Area ceiling

- Each area may cover at most 1,000,000 ha (10,000 km², `MAX_AREA_KM2`),
  measured after repair. That is less than a 1° square near the equator
  (about 12,300 km²). There is no minimum.
- The area is geodesic, measured on the WGS84 ellipsoid with pyproj's
  `Geod`, as PostGIS `ST_Area(geography)` measures `aois.area_km2`. The rings
  are oriented first (`shapely.orient_polygons`): pyproj's area is signed by
  ring direction, so without that a hole wound like its outline would be
  added, and parts wound opposite ways would cancel out.
- Over the limit, the error gives the area in hectares, rounded up:
  `feature 2: area is 1,230,878 ha; the limit is 1,000,000 ha (10,000 km²)`.

## Limits and errors

Constants in `src/api/services/area_upload.py`:

| Condition | Status | Body |
| --- | --- | --- |
| File over 10 MB (`MAX_UPLOAD_BYTES`) | 413 | `{"detail": "file too large; the limit is 10 MB"}` |
| Over 500 features (`MAX_FEATURES`) | 422 | `{"detail": {"errors": ["too many rows; the limit is 500"]}}` (`features` for shapefile and GeoJSON) |
| An area over 1,000,000 ha (`MAX_AREA_KM2`) | 422 | `{"detail": {"errors": ["feature 2: area is 1,230,878 ha; the limit is 1,000,000 ha (10,000 km²)"]}}` |
| Zip expanding past 200 MB (`MAX_UNCOMPRESSED_BYTES`) | 422 | `{"detail": {"errors": ["zip contents expand to 240 MB; the limit is 200 MB"]}}` |
| Unreadable zip, or a CRS with no path to WGS84 | 422 | `{"detail": {"errors": ["could not reproject the shapefile to WGS84: …"]}}` |
| Invalid content | 422 | `{"detail": {"errors": ["row 3: geom is empty", …]}}` |
| Extension not in `FORMATS` | 415 | `{"detail": "unsupported file type; upload a CSV (.csv), Zipped shapefile (.zip) or GeoJSON (.geojson, .json) file"}` |
| Missing/invalid bearer token | 401 | standard auth error |

Validation is all-or-nothing: every problem in the file is collected and
returned together, and nothing is created. Problems belonging to one row are
indexed (`row N` for CSV data rows, `feature N` for shapefile and GeoJSON
features, counting from 1); file-level problems, such as the row cap, carry no index.
A file over the cap still lists the problems found in its first 500
features, followed by the cap error.

Other per-feature errors include `geometry must be a Polygon or MultiPolygon,
got Point`, `geometry is missing`, `coordinates out of range; geom must be
WGS84 lon/lat degrees`, `coordinates must be finite numbers`, `shape spans
more than 180° of longitude; …`, `boundary is not closed`, `geometry is
invalid and could not be repaired`, `properties must not contain NaN or
Infinity` and `duplicate property: name` (GeoJSON). A CSV with two `name`
columns gets one file-level error, `duplicate column: name`.

## Logging

The upload endpoint logs one structured line per request, event
`area_upload`:

| Field | Meaning |
| --- | --- |
| `format` | The file's extension, such as `.csv`, or null |
| `file_bytes` | The file's size as received |
| `areas` | Areas created |
| `repaired` | How many of those were repaired |
| `outcome` | `created`; `rejected` (415, 413 or 422); or `failed` (an error while saving, so the request is a 500) |
| `errors` | The number of errors: 0 when `created`, the 422's error count, or 1 for a 413, 415 or `failed` |

## Frontend integration

Show the rules from `GET /api/custom_areas/upload/requirements` (no token
needed; cached for an hour) rather than hard-coding the formats and limits.
Use `name_fallback` to explain how unnamed areas will be named.

Upload with a progress bar. Upload progress is reported by the browser
against the plain multipart POST; no chunked-upload protocol is involved.
Use axios or XHR — `fetch` cannot report upload progress. Do not set
`Content-Type`; the browser adds the multipart boundary.

```js
const fd = new FormData();
fd.append("file", fileInput.files[0]); // keep the .csv/.zip/.geojson filename

await axios.post("/api/custom_areas/upload", fd, {
  headers: { Authorization: `Bearer ${token}` },
  onUploadProgress: (e) => setProgress(Math.round((100 * e.loaded) / e.total)),
});
```

Handle the outcomes. On 422, show every entry of `detail.errors` — the file
failed as a whole and nothing was created.

```js
try {
  const { data } = await upload(file);
  // refetch the list; select/zoom via data.areas ids.
  // data.areas[i].repaired: tell the user that shape was fixed.
} catch (err) {
  const res = err.response;
  if (res?.status === 422) showErrors(res.data.detail.errors);
  else if (res?.status === 413 || res?.status === 415) showError(res.data.detail);
  else showError("Upload failed");
}
```

List with pagination. `GET /api/custom_areas` takes `limit` (1–100, default
50) and `offset`, ordered newest first. When another page exists, the
`X-Next-Offset` response header holds the next offset; it is exposed through
CORS. An unparameterized call returns only the first 50 rows — code that
assumed the list returns everything must follow the header.

```js
async function fetchAllAreas() {
  const areas = [];
  let offset = 0;
  while (offset != null) {
    const res = await axios.get("/api/custom_areas", {
      params: { limit: 100, offset },
      headers: { Authorization: `Bearer ${token}` },
    });
    areas.push(...res.data);
    const next = res.headers["x-next-offset"]; // absent on the last page
    offset = next != null ? Number(next) : null;
  }
  return areas;
}
```

Distinguish uploaded from drawn areas by `upload_batch_id`; `properties`
holds the file's extra columns/attributes. Leave out `_gnw` when showing
those attributes: it is GNW's record of where the area came from.

```js
const uploaded = areas.filter((a) => a.upload_batch_id != null);
const byBatch = Map.groupBy(uploaded, (a) => a.upload_batch_id);
```

## Out of scope

- **Delete a whole upload** — straightforward now that the batch id exists;
  add an index on `upload_batch_id` in the same change.
- **KML** — one more reader returning `RawFeature`s, plus one `FORMATS`
  entry; the shared rules and the write path come with it.
- **Drawn areas** — `POST /api/custom_areas` does not apply the shared
  rules yet (no repair, area ceiling or 2D conversion).
- **Buffering** — PZB-1620; it fills in the requirements' `buffer`.
- **Bare GeoJSON geometries** — a file holding only a geometry, with no
  `Feature` around it, is still rejected. The rule dates from when every area
  needed a `name` property; now that names fall back to the file name, such a
  file could be accepted as one unnamed feature.
- **A minimum area** — the frontend's GeoJSON path for single areas rejects
  areas smaller than 0.1 km²; uploads have no minimum.
- **Larger files** — past these caps, switch to presigned-URL upload to
  S3/minio with an async processing job and a status endpoint, rather than
  raising the constants.
- **Owner-scoping registry refactor** — not needed for this design; required
  before any future non-`custom` user-owned source.
