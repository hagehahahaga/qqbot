from .MaimaiDXStatusService import MAIMAIDX_STATUS_SERVICE
from abstract.command import COMMAND_GROUP, ask_for_wait
from abstract.message import *
from abstract.session import *


@COMMAND_GROUP.register_command(('maimai', '舞萌状态'), 1)
@ask_for_wait
def maimai(message: MESSAGE, session: Session, args):
    """舞萌 DX 服务状态: 无参数看总览, ``nodes`` 看服务列表, 标识或名称看单服务延迟统计."""
    night = at_night()
    try:
        match args:
            case []:
                message.reply(ImagePart(MAIMAIDX_STATUS_SERVICE.render(night)))

            case ['nodes']:
                message.reply(
                    TextImagePart(
                        [
                            f'{node.KEY} - {node.NAME}' for node in MAIMAIDX_STATUS_SERVICE.result[1].values()
                        ]
                    )
                )

            case [key]:
                nodes = MAIMAIDX_STATUS_SERVICE.result[1]
                node = nodes.get(key) or next((node for node in nodes.values() if node.NAME == key), None)
                if node is None:
                    message.reply_text(f'没有{key}这个服务.')
                    return
                message.reply(ImagePart(node.stat_render()))

            case final:
                message.reply_text(f'匹配 {final} 失败, 检查输入.')
    except TimeoutError:
        message.reply_text('状态数据还没有拉取到, 请稍后再试.')
