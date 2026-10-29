from typing import Optional

from abstract.bases.cached_property import cached_property


class Cab:
    registered_features = []

    def __init__(self, arcade_hash: bytes, name: str):
        self.arcade_hash = arcade_hash
        self.name = name

    @classmethod
    def register_feature(cls, name, t: Optional[type] = None) -> cached_property: ...

    @property
    def exists(self) -> bool: ...

    def create(self): ...

    def remove(self): ...

    @cached_property
    def slot(self) -> int: ...

    @slot.setter
    def slot(self, value: int): ...

    @cached_property
    def tracks(self) -> int: ...

    @tracks.setter
    def tracks(self, value: int): ...

    @cached_property
    def must_pickup(self) -> bool: ...

    @must_pickup.setter
    def must_pickup(self, value: bool): ...

    @cached_property
    def pickup_bonus(self) -> bool: ...

    @pickup_bonus.setter
    def pickup_bonus(self, value: bool): ...

    @cached_property
    def num(self) -> Optional[int]: ...

    @num.setter
    def num(self, value: Optional[int]): ...
