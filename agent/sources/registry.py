from agent.core.errors import UnknownSourceError
from agent.sources.base import Source
from agent.sources.database import DatabaseSearchSource
from agent.sources.fixture import FixtureSource
from agent.sources.funding import FundingNewsSource
from agent.sources.google_maps import GoogleMapsSource
from agent.sources.job_posts import JobPostingsSource
from agent.sources.launches import ProductLaunchSource
from agent.sources.social import SocialListeningSource

SOURCES: dict[str, type[Source]] = {
    cls.name: cls
    for cls in (
        FixtureSource,
        JobPostingsSource,
        FundingNewsSource,
        SocialListeningSource,
        DatabaseSearchSource,
        ProductLaunchSource,
        GoogleMapsSource,
    )
}


def get_source(name: str) -> type[Source]:
    try:
        return SOURCES[name]
    except KeyError:
        raise UnknownSourceError(name, sorted(SOURCES)) from None
