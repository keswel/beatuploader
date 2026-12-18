from app.config import get_settings
from app.models.platform import PlatformProvider
from app.services.platforms.base import PlatformConnector
from app.services.platforms.beatstars import BeatStarsConnector
from app.services.platforms.sandbox import SandboxConnector
from app.services.platforms.soundcloud import SoundCloudConnector
from app.services.platforms.youtube import YouTubeConnector

_REGISTRY: dict[PlatformProvider, PlatformConnector] = {
    PlatformProvider.youtube: YouTubeConnector(),
    PlatformProvider.soundcloud: SoundCloudConnector(),
    PlatformProvider.beatstars: BeatStarsConnector(),
}


# Built on first use, and only in the sandbox.
_SANDBOX_REGISTRY: dict[PlatformProvider, PlatformConnector] = {}


def _registry() -> dict[PlatformProvider, PlatformConnector]:
    """The sandbox swaps every connector for a fake, so no real one is
    reachable from it (see services/platforms/sandbox.py)."""
    if not get_settings().sandbox:
        return _REGISTRY
    if not _SANDBOX_REGISTRY:
        _SANDBOX_REGISTRY.update({p: SandboxConnector(c) for p, c in _REGISTRY.items()})
    return _SANDBOX_REGISTRY


def get_connector(provider: PlatformProvider) -> PlatformConnector:
    connector = _registry().get(provider)
    if connector is None:
        raise ValueError(f"No connector registered for provider: {provider}")
    return connector


def list_connectors() -> list[PlatformConnector]:
    return list(_registry().values())
