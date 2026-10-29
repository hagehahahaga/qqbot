from abstract.bases.cached_property import cached_property


class Group:
    @cached_property
    def auto_repeat(self) -> bool: ...

    @auto_repeat.setter
    def auto_repeat(self, value: bool): ...
