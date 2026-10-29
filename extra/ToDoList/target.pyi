from abstract.bases.cached_property import cached_property


class User:
    @cached_property
    def todo_notice(self) -> bool: ...

    @todo_notice.setter
    def todo_notice(self, value: bool): ...
