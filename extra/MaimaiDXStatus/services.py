import time

from abstract.bases.importer import at_midnight

from abstract.bot import BOT
from abstract.apis.table import GROUP_OPTION_TABLE
from abstract.message import *
from abstract.bases.exceptions import *

from extra.MaimaiDXStatus import MAIMAIDX_STATUS_SERVICE


@BOT.register_service('maimai_status_noticer', 20, True)
def maimai_status_noticer():
    """每 20 秒拉取一次状态, 状态变化时向开启 maimai_notice 的群推送提醒."""
    try:
        result = MAIMAIDX_STATUS_SERVICE.update_status()
    except (requests.exceptions.RequestException, ValueError, KeyError):
        # 连不上、超时、返回非 JSON(JSONDecodeError 属 ValueError)、缺字段都按接口不可用处理
        LOG.WAR('mai.chongxi.us is now unavailable.')
        time.sleep(40)
        return

    text = '\n'.join(
        f'{status["name"]}好像{status["state_text"]}了.' for status in result.values()
    )
    if not text:
        return

    case = 'where maimai_notice = 1'
    if at_midnight():
        case += ' and night_disturb = 1'
    for group_id, in GROUP_OPTION_TABLE.get_all(case, (), "id"):
        group_id = int(group_id)
        try:
            GroupMessage(text, Group(group_id)).send()
        except GroupNotJoined:
            Group(group_id).maimai_notice = False
            LOG.WAR(f'Group {group_id} not joined, option maimai_notice set to 0.')

        except SendFailure as e:
            LOG.WAR(e)
        except Exception as e:
            LOG.ERR(e)
