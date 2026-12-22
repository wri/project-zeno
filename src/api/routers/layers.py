"""Public map layers: the registry of layer keys and the resolver.

See ``src/agent/datasets/layer_refs.py`` for what a layer reference is. Both
endpoints need no sign-in, like ``/api/datasets/catalog``: they describe
public tiles and hold no user data.
"""

import asyncio

from fastapi import APIRouter

from src.agent.datasets.layer_refs import layer_registry, resolve_layer_ref
from src.api.schemas import (
    LayerRegistryResponse,
    LayerResolveRequest,
    LayerResolveResponse,
)

router = APIRouter()


@router.get("/api/layers")
async def list_layers() -> LayerRegistryResponse:
    """Every public layer key, with its aliases, name, controls and
    sub-layers. The frontend builds legend controls from it."""
    return LayerRegistryResponse(layers=layer_registry())


@router.post("/api/layers/resolve")
async def resolve_layers(request: LayerResolveRequest) -> LayerResolveResponse:
    """The tiles for each layer reference, in the request order.

    A reference that does not resolve comes back with ``resolved: false``
    and a reason. The frontend drops it and tells the user what it dropped.
    The status is 200 in that case too, so one bad reference in a shared
    link does not lose the other layers.
    """
    results = await asyncio.gather(
        *(resolve_layer_ref(ref) for ref in request.layers)
    )
    return LayerResolveResponse(layers=list(results))
