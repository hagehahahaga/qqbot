from pydantic import BaseModel, ConfigDict, model_validator, Field, FilePath
from pydantic import AnyHttpUrl, AnyWebsocketUrl, HttpUrl
from pydantic.networks import IPv4Address
from typing import Optional, Literal, Annotated, TypeAlias
import pydantic_string_url

from .importer import json, pathlib


class ConfiguredBaseModel(BaseModel):
        model_config = ConfigDict(
            frozen=True,
            extra='forbid',
            strict=True,
            str_strip_whitespace=True,
            validate_assignment=True,
            populate_by_name=True,
        )


class BaseConfig(ConfiguredBaseModel):
    @classmethod
    def load(cls, file: pathlib.Path | str):
        with open(file, 'r', encoding='utf-8') as f:
            data = json.load(f)

        return cls.model_validate(data)


class Config(BaseConfig):
    class FrameServerConfigWS(ConfiguredBaseModel):
        mode: Literal['ws']
        url: AnyWebsocketUrl

    class FrameServerConfigHttp(ConfiguredBaseModel):
        mode: Literal['http']
        url: AnyHttpUrl
        port: Annotated[int, Field(gt=1024, lt=65536)]
        token: str

    class FrameServerConfigHybrid(ConfiguredBaseModel):
        mode: Literal['hybrid']
        host: Annotated[IPv4Address, Field(strict=False)]
        server_port: Annotated[int, Field(gt=0, lt=65536)]
        token: str

    class SqlConfig(ConfiguredBaseModel):
        host: str
        user: str
        password: str
        database: str

    class BotConfig(ConfiguredBaseModel):
        available_ids: list[int] = Field(min_length=1)
        must_at: bool = False
        command_prefixes: Optional[list[str]] = Field(default=None, min_length=1)
        operators: list[int] = Field(min_length=1)

    class CommandsConfig(ConfiguredBaseModel):
        class RandomPic(ConfiguredBaseModel):
            default_tags: str = 'tag=萝莉|少女&tag=白丝|黑丝'

        class PicSearching(ConfiguredBaseModel):
            ascii2d_proxy: Optional[HttpUrl] = None

        class ChatAIConfig(ConfiguredBaseModel):
            @model_validator(mode='after')
            def check_ai_config_consistency(self) -> Config.CommandsConfig.ChatAIConfig:
                # 判断各字段是否“有效”
                has_api_key = bool(self.api_key)  # 非空字符串
                has_base_url = self.base_url is not None
                has_characters = bool(self.characters)  # 非空字典

                # 三者有效状态必须相同：全 True 或全 False
                if not (has_api_key == has_base_url == has_characters):
                    raise ValueError(
                        'Either all of api_key, base_url, and characters must be provided (non-empty), '
                        'or all must be empty (api_key="", base_url=None, characters={}).'
                    )
                return self

            class Character(ConfiguredBaseModel):
                class Prompt(ConfiguredBaseModel):
                    role: Literal['system', 'assistant']
                    content: str

                vision: bool = False
                r18: bool = False
                prompts: list[Prompt]

            api_key: Optional[str] = None
            base_url: Optional[HttpUrl] = None
            characters: dict[str, Character] = Field(default_factory=dict)

        chat_ai: ChatAIConfig = Field(default_factory=ChatAIConfig)
        random_pic: RandomPic = Field(default_factory=RandomPic)
        pic_searching: PicSearching = Field(default_factory=PicSearching)

    frame_server_config: FrameServerConfig
    sql_config: SqlConfig
    bot_config: BotConfig
    commands_configs: CommandsConfig = Field(default_factory=CommandsConfig)
    log_level: Literal['DEB', 'INF', 'WAR', 'ERR'] = 'INF'
    zh_font_path: FilePath = Field(default=pathlib.Path('C:/Windows/Fonts/msyh.ttc'), strict=False)
    proxies: Optional[dict[str, pydantic_string_url.HttpUrl]] = None


FrameServerConfig: TypeAlias = Annotated[
    Config.FrameServerConfigWS | Config.FrameServerConfigHttp | Config.FrameServerConfigHybrid,
    Field(discriminator='mode')
]


CONFIG = Config.load('./config.json')
