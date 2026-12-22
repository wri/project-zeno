"""ui_context slots: a value overwrites a selection, null clears it."""

from src.api.services.chat import ui_context_updates


async def test_null_slots_clear_their_state_fields():
    messages, updates = await ui_context_updates(
        {
            "aoi_selected": None,
            "dataset_selected": None,
            "daterange_selected": None,
        }
    )

    assert updates == {
        "aoi_selection": None,
        "dataset": None,
        "start_date": None,
        "end_date": None,
    }
    assert messages == [
        "User removed the AOI in UI\n\n",
        "User removed the dataset in UI\n\n",
        "User removed the daterange in UI",
    ]


async def test_a_value_and_a_clear_in_one_request():
    messages, updates = await ui_context_updates(
        {
            "daterange_selected": {
                "start_date": "2018-01-01",
                "end_date": "2022-12-31",
            },
            "aoi_selected": None,
        }
    )

    assert updates == {
        "start_date": "2018-01-01",
        "end_date": "2022-12-31",
        "aoi_selection": None,
    }
    assert messages[1] == "User removed the AOI in UI\n\n"


async def test_an_area_with_a_bbox_overwrites_the_selection():
    aoi = {
        "name": "Pará",
        "source": "gadm",
        "src_id": "BRA.14_1",
        "bbox": [1, 2, 3, 4],
    }

    _, updates = await ui_context_updates(
        {"aoi_selected": {"aoi": aoi, "aoi_name": "Pará"}}
    )

    assert updates == {"aoi_selection": {"aois": [aoi], "name": "Pará"}}
