import pathlib

from abstract.command import COMMAND_GROUP, ask_for_wait, cost
from abstract.message import MESSAGE, RecordPart
from abstract.session import Session


@COMMAND_GROUP.register_command(('say', '说', '语录'), info='随机电棍语录')
@ask_for_wait
@cost(2)
def say(message: MESSAGE, session: Session):
    from abstract.bases.importer import random
    message.reply(
        RecordPart(
            random.choice(
                list((pathlib.Path(__file__).parent / 'assets').iterdir())
            )
        )
    )
