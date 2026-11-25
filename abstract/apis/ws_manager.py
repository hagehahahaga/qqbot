from abstract.bases.importer import json, queue, threading, time, uuid
from pydantic import JsonValue
from typing import Optional

from websockets.sync.client import ClientConnection, connect
from websockets import ConnectionClosed, InvalidMessage, State

from abstract.bases.exceptions import SendTimeout
from abstract.bases.log import LOG


class _RequestPipe(queue.Queue):
    """等待单个请求响应的队列, 记录接口名以便断线时构造带上下文的异常."""

    def __init__(self, action: str):
        super().__init__()
        self.action = action


class WSManager:
    RESPONSE_TIMEOUT = 300  # 单次请求等待响应的最长秒数, 超时后判定该请求已丢失

    def __init__(self, url: str):
        self._url = url
        self.action_recv_map: dict[str, _RequestPipe] = {}
        self._data_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._reconnect_lock = threading.Lock()
        self._con: ClientConnection = self._connect()

    @staticmethod
    def _auto_retry(func):
        def wrapper(self: WSManager, *args, **kwargs):
            while True:
                try:
                    return func(self, *args, **kwargs)
                except Exception as e:
                    match e:
                        case ConnectionClosed():
                            LOG.WAR(f'WS服务端已断开.')
                        case TimeoutError() | ConnectionError() | InvalidMessage():
                            LOG.WAR('WS服务端连接超时.')
                        case _:
                            raise
                    time.sleep(5)

        return wrapper

    @staticmethod
    def _ensure_connection(func):
        def wrapper(self: WSManager, *args, **kwargs):
            if not self.connected:
                with self._reconnect_lock:
                    if not self.connected:
                        self._connect()

            return func(self, *args, **kwargs)

        return wrapper

    @property
    def connected(self):
        return self._con.state is State.OPEN

    @_auto_retry
    def _connect(self):
        con = connect(
            self._url,
            open_timeout=None,
            max_size=None
        ).__enter__()
        # 旧连接上在途的响应已不可能送达, 直接给其等待方放入异常, 而不是干等到超时
        with self._data_lock:
            self._con = con
            capture = list(self.action_recv_map.values())

        for pipe in capture:
            try:
                pipe.put(SendTimeout(pipe.action))
            except queue.ShutDown:
                pass
        return con

    def _receive(self) -> Optional[dict]:
        try:
            data = json.loads(self._con.recv(timeout=35))
        except TimeoutError:
            # 空闲超时: 连接本身仍然正常, 只是这段时间没有收到数据, 不能当作断线处理
            return None
        
        if 'echo' in data:
            try:
                with self._data_lock:
                    pipe = self.action_recv_map.get(data['echo'])

                if pipe:
                    pipe.put(data)
            except queue.ShutDown:
                # 没有等待方(已超时放弃)的迟到响应, 直接丢弃
                pass
            return None
        
        return data
    
    @_auto_retry
    @_ensure_connection
    def _receive_loop(self):
        LOG.INF('WS服务端已连接, 正在接收回调.')
        while True:
            self._receive()
    
    @_auto_retry
    @_ensure_connection
    def send(self, action: str, params: JsonValue = None, *, echo: Optional[str] = None) -> dict:
        if params is None:
            params = {}
        if echo is None:
            echo = str(uuid.uuid7())
        pipe = _RequestPipe(action)
        
        try:
            with self._data_lock:
                self.action_recv_map[echo] = pipe

            with self._send_lock:
                self._con.send(
                    json.dumps(
                        {
                            'action': action, 'params': params, 'echo': echo
                        }
                    )
                )
            data = pipe.get(timeout=self.RESPONSE_TIMEOUT)
            if isinstance(data, BaseException):
                raise data
            return data
        except queue.Empty:
            # 不能无限等待响应: 响应一旦丢失, 调用线程会静默卡死, 且不会产生任何异常或日志
            raise SendTimeout(action)
        finally:
            pipe.shutdown(True)
            with self._data_lock:
                self.action_recv_map.pop(echo, None)
