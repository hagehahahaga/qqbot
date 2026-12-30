from typing import Optional

from abstract.bases.cached_property import cached_property

from .tables import ARCADES_CABS_TABLE


class Cab:
    registered_features = []

    def __init__(self, arcade_hash: bytes, name: str):
        self.arcade_hash = arcade_hash
        self.name = name

    @classmethod
    def register_feature(cls, name, t: Optional[type] = None):
        assert name not in cls.registered_features, f"注册失败! 特性 {name} 已存在."
        @cached_property
        def feature(self: Cab):
            result = ARCADES_CABS_TABLE.get(
                'where hash = %s and name = %s',
                (self.arcade_hash, self.name),
                name
            )[0]

            if not t is None:
                result = t(result)

            return result

        @feature.setter
        def feature(self: Cab, value):
            if not (t is None or isinstance(value, t)):
                value = t(value)

            ARCADES_CABS_TABLE.set(
                'where hash = %s and name = %s',
                (self.arcade_hash, self.name),
                **{name: value}
            )

        feature.__set_name__(cls, name)
        setattr(cls, name, feature)
        cls.registered_features.append(name)
        return feature


    @property
    def exists(self) -> bool:
        return ARCADES_CABS_TABLE.find_exists(
            hash=self.arcade_hash, name=self.name
        )

    def create(self):
        assert len(self.name) < 11, '机台名长度应小于11.'
        assert self.name.isalnum(), '机台名不符合要求.'
        assert not self.exists, f'Cab {self.name} already exists'
        ARCADES_CABS_TABLE.add(
            hash=self.arcade_hash, name=self.name
        )

    def remove(self):
        assert self.exists, f'Cab {self.name} does not exist'
        ARCADES_CABS_TABLE.delete(
            'where (hash, name) = (%s, %s)',
            (self.arcade_hash, self.name)
        )

    @cached_property
    def num(self) -> Optional[int]:
        return ARCADES_CABS_TABLE.get(
            'where hash = %s and name = %s',
            (self.arcade_hash, self.name),
            'num'
        )[0]

    @num.setter
    def num(self, value: Optional[int]):
        ARCADES_CABS_TABLE.set(
            'where hash = %s and name = %s',
            (self.arcade_hash, self.name),
            num=value
        )


for feature, t in {
    'slot': int,
    'tracks': int,
    'must_pickup': bool,
    'pickup_bonus': bool
}.items():
    Cab.register_feature(feature, t)
