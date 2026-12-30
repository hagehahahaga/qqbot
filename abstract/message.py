from datetime import datetime
from math import ceil
from typing import Generator, Optional, overload, Sequence

from abstract.bases.importer import abc, base64, pathlib, requests, dispatch, PIL, io, at_night

from abstract.bases.config import CONFIG
from abstract.target import User, Group
from abstract.apis.frame_server import ONEBOT_SERVER
from abstract.bases.log import LOG


class BasePart(abc.ABC):
    NAME: str
    @abc.abstractmethod
    def get_json(self): ...


class RecordPart(BasePart):
    NAME = '语音消息'
    @overload
    def __init__(self, file: pathlib.Path):
        self.record = file.read_bytes()

    @overload
    def __init__(self, record: bytes):
        self.record = record

    @dispatch
    def __init__(self, *args, **kwargs): ...

    def get_json(self):
        return {
            'type': 'record',
            'data': {
                'file': f'base64://{base64.urlsafe_b64encode(self.record).decode()}'
            }
        }


class ReplyPart(BasePart):
    NAME = '回复消息'
    def __init__(self, id: int):
        self.id = id

    def get_reply_message(self):
        return Message(
            ONEBOT_SERVER.get_msg(
                self.id
            )
        )

    def get_json(self):
        return {
            'type': 'reply',
            'data': {
                'id': self.id
            }
        }


class AtPart(BasePart):
    NAME = '@消息'
    def __init__(self, target: User):
        assert type(target) is User
        self.target = target

    def get_json(self):
        return {
            'type': 'at',
            'data': {
                'qq': str(self.target.id)
            }
        }

    def __repr__(self):
        return f'<{self.__class__.__name__} @{self.target}>'


class TextPart(BasePart):
    NAME = '文本消息'
    def __init__(self, text: str):
        self.text: str = text

    def get_json(self):
        return {
            'type': 'text',
            'data': {
                'text': self.text
            }
        }

    def to_args(self) -> list[str]:
        return list(
            filter(
                lambda a: a,
                self.text.split(' ')
            )
        )

    def __repr__(self):
        return f'<{self.__class__.__name__} {self.text}>'


class ImagePart(BasePart):
    NAME = '图片消息'
    def __init__(self, data: Optional[bytes] = None, url: Optional[str] = None):
        self.data = data
        self.url = url
        assert data or url, 'None has been entered.'

    @property
    def image(self):
        if self.data:
            return self.data
        if self.url:
            self.data = requests.get(self.url).content
            return self.data
        raise ValueError('The image neither has data nor url!')

    def get_json(self):
        if self.data:
            return {
                'type': 'image',
                'data': {
                    'file': f'base64://{base64.urlsafe_b64encode(self.image).decode()}'
                }
            }
        else:
            return {
                'type': 'image',
                'data': {
                    'file': self.url
                }
            }


class TextImagePart(ImagePart):
    def __init__(self, text: str | list[str], night: Optional[bool] = None):
        if night is None:
            night = at_night()
        # 处理文本输入
        if isinstance(text, str):
            text = text.removeprefix('\n').split('\n')

        # 设置颜色
        if night:
            bg_color = (0, 0, 0)
            text_color = (255, 255, 255)
        else:
            bg_color = (255, 255, 255)
            text_color = (0, 0, 0)

        # 设置字体
        font_path = CONFIG.zh_font_path
        font_size = 24
        font = PIL.ImageFont.truetype(font_path, font_size)

        # 计算文本尺寸
        line_height = font_size + 10
        max_width = 0
        for line in text:
            if line:
                bbox = font.getbbox(line)
                line_width = bbox[2] - bbox[0]
                if line_width > max_width:
                    max_width = line_width

        # 设置图片尺寸，添加边距
        margin = 20
        img_width = ceil(max_width + 2 * margin)
        img_height = len(text) * line_height + 2 * margin

        # 创建图片
        img = PIL.Image.new('RGB', (img_width, img_height), bg_color)
        draw = PIL.ImageDraw.Draw(img)

        # 绘制文本
        for i, line in enumerate(text):
            if line:
                draw.text(
                    (margin, margin + i * line_height),
                    line,
                    font=font,
                    fill=text_color
                )

        # 保存为字节流
        buffer = io.BytesIO()
        img.save(buffer, format='PNG')
        buffer.seek(0)

        super().__init__(data=buffer.getvalue())


class FacePart(BasePart):
    NAME = '表情消息'
    def __init__(self, id: str):
        self.id = id

    def get_json(self):
        return {
            'type': 'face',
            'data': {
                'id': self.id
            }
        }


class NodePart(BasePart):
    NAME = '节点消息'
    def __init__(self, sender: User, content: Sequence[MESSAGE_PART]):
        self.sender = sender
        self.content = content

    def get_json(self):
        return {
            'type': 'node',
            'data': {
                'user_id': self.sender.id,
                'nickname': self.sender.name,
                'content': list(
                    map(
                        lambda a: a.get_json(),
                        self.content
                    )
                )
            }
        }


MESSAGE_PART = RecordPart | ReplyPart | AtPart | TextPart | ImagePart | FacePart | NodePart


class BaseMessage(abc.ABC):
    send_api: classmethod
    target: User | Group
    # 统一存成列表: 构造时可以传单个 part 或 part 序列, 存下来一直是 list
    parts: list[MESSAGE_PART]

    def __init__(self, data):
        self.data = data
        self.raw = data['raw_message']
        self.time = datetime.fromtimestamp(data['time']).astimezone()
        self.sender = User(
            data['sender']
        )
        self.message_id = data['message_id']
        self.parts = []
        for message_part in data['message']:
            match message_part['type']:
                case 'reply':
                    self.parts.append(ReplyPart(message_part['data']['id']))
                case 'at':
                    self.parts.append(
                        AtPart(
                            target=User(int(message_part['data']['qq']))
                        )
                    )
                case 'text':
                    if not message_part['data']['text'].strip():
                        continue
                    self.parts.append(TextPart(message_part['data']['text'].strip()))
                case 'image':
                    url = '/'.join(['http:'] + message_part['data']['url'].split('/')[1:])

                    self.parts.append(ImagePart(url=url))
                case 'record':
                    self.parts.append(
                        RecordPart(
                            ONEBOT_SERVER.get_record(message_part['data']['file'])
                        )
                    )
                case 'face':
                    self.parts.append(FacePart(message_part['data']['id']))
                case 'forward':
                    self.parts.extend(
                        map(
                            lambda a: Message(a).get_node(),
                            ONEBOT_SERVER.get_forward_msg(
                                message_part['data']['id']
                            )
                        )
                    )
                case 'json':
                    continue
                case final:
                    raise ValueError(f'Uncased message type {final}!')

    def __repr__(self) -> str:
        return f'<{self.__class__.__name__} {self.sender} -> {self.target}: {self.get_json()}> at {hex(id(self))}'

    def __str__(self) -> str:
        return f'{self.time} {self.__class__.__name__} {self.sender} -> {self.target}: {self.raw}'

    def get_json(self):
        return list(
            map(
                lambda a: a.get_json(),
                self.parts
            )
        )

    def get_node(self):
        return NodePart(self.sender, self.parts)

    def send(self):
        message = get_message(self.send_api(message=self))
        LOG.INF(f'Sent to {message.target}:  {message.data["raw_message"]}')
        LOG.DEB(repr(self))
        return message

    @abc.abstractmethod
    def reply(self, messages: list | MESSAGE_PART) -> MESSAGE: ...

    def reply_text(self, text: str) -> MESSAGE:
        return self.reply(
            TextPart(
                text=text
            )
        )

    def get_parts_by_type[T: MESSAGE_PART](self, part_type: type[T]) -> list[T]:
        return list(
            filter(
                lambda a: isinstance(a, part_type),
                self.parts
            )
        )

    def split_when(self, condition) -> Generator[list[MESSAGE_PART] | MESSAGE_PART]:
        for out in split_when(self.parts, condition):
            yield out

    def delete(self):
        ONEBOT_SERVER.delete_msg(self.message_id)
        LOG.DEB(f'Deleted message {self}')

    @classmethod
    def register_attr(cls, func):
        assert not hasattr(cls, func.__name__), f"注册失败!方法 {func.__name__} 已存在."
        setattr(cls, func.__name__, func)
        return func


class PrivateMessage(BaseMessage):
    send_api = ONEBOT_SERVER.send_private_msg

    @overload
    def __init__(self, data: dict):
        super().__init__(data)
        self.target = User(data.get('target_id', BOT_USER.id))

    @overload
    def __init__(self, text: str | None, target: User):
        if text is None:
            text = 'None'
        self.__init__([TextPart(text)], target)

    @overload
    def __init__(self, messages: Sequence[MESSAGE_PART] | MESSAGE_PART, target: User):
        self.parts = list(messages) if isinstance(messages, Sequence) else [messages]
        self.target = target
        self.sender = BOT_USER

    @dispatch
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    @overload
    def reply(self, message: list[NodePart]) -> MESSAGE:
        return PrivateMessage(
            message,
            self.sender
        ).send()

    @overload
    def reply(self, message: RecordPart) -> MESSAGE:
        return PrivateMessage(
            message, self.sender
        ).send()

    @overload
    def reply(self, messages: list[MESSAGE_PART]) -> MESSAGE:
        return PrivateMessage(
            [
                ReplyPart(
                    id=self.message_id
                ),
            ] + messages,
            self.sender
        ).send()

    @overload
    def reply(self, *messages: MESSAGE_PART):
        return self.reply(
            list(messages)
        )

    @dispatch
    def reply(self, *args, **kwargs):
        ...

    def reply_text(self, text: str) -> MESSAGE:
        return super().reply_text(text.removeprefix('\n'))


class GroupMessage(BaseMessage):
    send_api = ONEBOT_SERVER.send_group_msg

    @overload
    def __init__(self, data: dict):
        super().__init__(data)
        self.target: Group = Group(data['group_id'])

    @overload
    def __init__(self, text: str | None, target: Group):
        if text is None:
            text = 'None'
        self.__init__([TextPart(text)], target)

    @overload
    def __init__(self, messages: Sequence[MESSAGE_PART] | MESSAGE_PART, target: Group):
        self.parts = list(messages) if isinstance(messages, Sequence) else [messages]
        self.target = target
        self.sender = BOT_USER

    @dispatch
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    @overload
    def reply(self, message: list[NodePart]) -> MESSAGE:
        return GroupMessage(
            message,
            self.target
        ).send()

    @overload
    def reply(self, message: RecordPart) -> MESSAGE:
        return GroupMessage(
            message, self.target
        ).send()

    @overload
    def reply(self, messages: list[MESSAGE_PART]) -> MESSAGE:
        return GroupMessage(
            [
                ReplyPart(
                    id=self.message_id
                ),
                AtPart(
                    target=self.sender
                ),
                TextPart(
                    text=' '
                )
            ] + messages,
            self.target
        ).send()

    @overload
    def reply(self, *messages: MESSAGE_PART):
        return self.reply(
            list(messages)
        )

    @dispatch
    def reply(self, *args, **kwargs):
        ...


class Message:
    @overload
    def __new__(cls, data: dict):
        match data['message_type']:
            case 'private':
                return PrivateMessage(data)
            case 'group':
                return GroupMessage(data)
            case others:
                raise ValueError(f'Unknown message type {others}.')

    @overload
    def __new__(cls, message: list | MESSAGE_PART, target: User | Group):
        match target:
            case User():
                return PrivateMessage(message, target)
            case Group():
                return GroupMessage(message, target)

    @dispatch
    def __new__(cls, *args, **kwargs):
        ...


MESSAGE = PrivateMessage | GroupMessage


def get_message(message_id):
    return Message(
        ONEBOT_SERVER.get_msg(
            message_id
        )
    )


def split_when(inpu, condition) -> Generator[list[MESSAGE_PART] | MESSAGE_PART]:
    output = []
    for part in inpu:
        if condition(part):
            if output:
                yield output
                output = []
            yield part
            continue
        output.append(part)

    if output:
        yield output


BOT_USER = User(ONEBOT_SERVER.login_id)
