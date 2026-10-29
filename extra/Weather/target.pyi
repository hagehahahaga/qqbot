from abstract.bases.cached_property import cached_property


class Group:
    @cached_property
    def weather_notice(self) -> bool: ...

    @weather_notice.setter
    def weather_notice(self, value: bool): ...
