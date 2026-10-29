from abstract.bases.cached_property import cached_property


class Group:
    @cached_property
    def maimai_notice(self) -> bool: ...

    @maimai_notice.setter
    def maimai_notice(self, value: bool): ...
