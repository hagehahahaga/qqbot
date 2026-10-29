from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import tornado.web

from abstract.apis.ws_manager import WSManager
from abstract.bases.config import Config, CONFIG, FrameServerConfig
from abstract.bases.importer import json

from abstract.bases.log import LOG


class BaseReceiver(ABC):
    def __init__(self):
        self.callback: list[Callable[[dict,], None]] = []
        self.executor = ThreadPoolExecutor(max_workers=20, thread_name_prefix="ReceiverWorker")

    def register_callback(self, function: Callable[[dict,], None]) -> Callable[[dict,], None]:
        self.callback.append(function)
        return function
    
    @abstractmethod
    def start(self) -> None:
        ...


class WSMessageReceiver(BaseReceiver, WSManager):
    def __init__(self, url: str):
        WSManager.__init__(self, url)
        BaseReceiver.__init__(self)
    
    @WSManager._auto_retry
    @WSManager._ensure_connection
    def _receive_loop(self):
        LOG.INF('WS服务端已连接, 正在接受消息.')
        while True:
            data = self._receive()
            if data is None:
                continue
            
            for callback in self.callback:
                self.executor.submit(callback, data)
    
    def start(self):
        self._receive_loop()


class HttpMessageReceiver(BaseReceiver):
    class RootHandler(tornado.web.RequestHandler):
        def post(self):
            token: str = self.request.headers.get("Authorization")
            if not (token and token.removeprefix('Bearer ') == self.application.settings['token']):
                self.set_status(403)
                self.finish()
                return

            data = json.loads(self.request.body)
            for callback in self.application.settings['callbacks']:
                self.application.settings['executor'].submit(callback, data)
            self.write(json.dumps({}))
    
    def __init__(self, port: int, token: str):
        super().__init__()
        self.app = tornado.web.Application(
            [
                ('/', self.RootHandler)
            ],
            callbacks=self.callback,
            executor=self.executor,
            token=token
        )
        self.port = port
        self.token = token
        self.loop = tornado.ioloop.IOLoop.current()
    
    def start(self):
        LOG.INF(f'Receive server starting up at port {self.port}.')
        self.app.listen(self.port)
        self.loop.start()


class MessageReceiver:
    def __new__(cls, config: FrameServerConfig) -> BaseReceiver:
        if isinstance(config, Config.FrameServerConfigWS):
            return WSMessageReceiver(url=str(config.url))

        if isinstance(config, Config.FrameServerConfigHttp):
            return HttpMessageReceiver(port=config.port, token=config.token)

        if isinstance(config, Config.FrameServerConfigHybrid):
            return WSMessageReceiver(url=f'ws://{config.host}:{config.server_port}/?access_token={config.token}')

        raise ValueError(f'Unsupported config type {type(config)}')


LOG.INF('Initializing message receiver...')
MESSAGE_RECEIVER = MessageReceiver(CONFIG.frame_server_config)
LOG.INF(f'Message receiver loaded on mode {CONFIG.frame_server_config.mode}')
