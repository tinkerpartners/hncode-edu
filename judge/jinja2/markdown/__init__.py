from .. import registry
from judge.markdown import markdown as _markdown, PROFILE_BASIC


@registry.filter
def markdown(value, lazy_load=False, profile=PROFILE_BASIC):
    return _markdown(value, lazy_load, profile=profile)
