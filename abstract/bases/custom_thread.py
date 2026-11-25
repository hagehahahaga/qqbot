from abstract.bases.importer import threading, sys, dispatch, itertools
from typing import Optional, Any, Callable, Literal, Iterable, overload
from types import TracebackType

from abstract.bases.exceptions import CommandCancel


class CustomThread(threading.Thread):
    def __init__(
        self,
        group=None,
        target=None,
        name=None,
        args=(),
        kwargs=None,
        *,
        daemon=None,
        context=None
    ):
        super().__init__(
            group,
            target,
            name,
            args,
            kwargs,
            daemon=daemon,
            context=context
        )
        # Thread 的 _target/_args/_kwargs 是标准库的私有实现细节(类型存根里没有),
        # 自己存一份, run() 用自己这份
        self._task: Optional[Callable] = target
        self._task_args: tuple[Any, ...] = tuple(args)
        self._task_kwargs: dict[str, Any] = dict(kwargs or {})
        self.status: Literal['IDLE', 'RUNNING', 'COMPLETED', 'CANCELLING', 'CANCELLED', 'ERROR'] = 'IDLE'
        self._result: Optional[Any] = None
        self._exception: Optional[BaseException] = None
        self._traceback: Optional[TracebackType] = None
        self.callback: set[Callable] = set()

    def _trace(self, frame: Any, event: str, arg: Any) -> Optional[Callable]:
        if self.status == 'CANCELLING':
            raise CommandCancel('用户取消.')
        return self._trace

    def get_result(self, timeout: Optional[float] = None) -> Any:
        """
        Wait for the thread to finish and return the result.
        If the thread raises an exception, it will be re-raised here.

        :param timeout: The maximum time to wait for the thread to finish. If None, wait indefinitely.
        :type timeout: Optional[float]
        :return: The result of the thread's target function.
        :rtype: Any
        :raises TimeoutError: If the thread does not finish within the specified timeout.
        :raises Exception: Re-raises any exception raised by the thread's target function.
        """
        self.join(timeout=timeout)
        if self.is_alive():
            raise TimeoutError('Thread did not finish within the specified timeout.')
        if self._exception:
            raise self._exception.with_traceback(self._traceback)
        return self._result

    def register_callback(self, function: Callable) -> None:
        """
        Register a callback function to be called when the thread finishes.
        The function should accept two arguments: the result and the exception (if any).

        :param function: The callback function to register.
        :type function: Callable[[Optional[Any], Optional[Exception]]]
        :return: None
        :rtype: None
        """
        self.callback.add(function)

    def stop(self, timeout: Optional[int | float] = 0) -> None:
        assert self.status == 'RUNNING', 'Cannot stop a thread that is not running.'
        self.status = 'CANCELLING'
        if threading.current_thread() is not self:
            self.join(timeout=timeout)

    def run(self) -> None:
        self.status = 'RUNNING'
        original_trace = sys.gettrace()
        try:
            sys.settrace(self._trace)
            if self._task is not None:
                self._result = self._task(*self._task_args, **self._task_kwargs)
            self.status = 'COMPLETED'
        except CommandCancel as e:
            self._exception = e
            self.status = 'CANCELLED'
        except BaseException as e:
            self._exception = e
            self._traceback = e.__traceback__
            self.status = 'ERROR'
            raise
        finally:
            sys.settrace(original_trace)
            for func in self.callback:
                try:
                    func(self._result, self._exception)
                except:
                    pass


class CustomThreadGroup:
    @overload
    def __init__(self, threads: Iterable[CustomThread]):
        self._threads = list(threads)
        self._result = []
        self.incomplete_thread_count = len(self._threads)
        self.completed_thread_count = 0
        self.status: Literal['IDLE', 'RUNNING', 'COMPLETED', 'CANCELLING', 'CANCELLED', 'ERROR'] = 'IDLE'
        self.complete_event = threading.Event()

    @overload
    def __init__(self, target: Callable, args: Iterable[tuple] = (), kwargs: Iterable[dict] = ()):
        self.__init__(
            [
                CustomThread(
                    target=target, args=arg or (), kwargs=kwarg
                ) for arg, kwarg in itertools.zip_longest(args, kwargs, fillvalue=None)
            ]
        )

    @dispatch
    def __init__(self, *args, **kwargs):
        ...
    
    def start(self) -> None:
        """
        Start all threads in the group.
        
        :return: None
        :rtype: None
        """
        assert self.status == 'IDLE', 'The Group has already been started.'
        assert self._threads, 'The Group has no threads to start.'
        self.status = 'RUNNING'
        for thread in self._threads:
            thread.register_callback(self._add_result)
            thread.start()

    def stop(self, timeout: Optional[int] = None) -> None:
        """
        Stop all running threads in the group.

        :return: None
        :rtype: None
        """
        self.status = 'CANCELLING'
        for thread in self._threads:
            if thread.status == 'RUNNING':
                thread.stop(None)
        self.status = 'CANCELLED'

    def _add_result(self, result: Optional[Any], exception: Optional[Exception]) -> None:
        self._result.append(result if result is not None else exception)
        self.incomplete_thread_count -= 1
        if result:
            self.completed_thread_count +=1
        if self.incomplete_thread_count != 0:
            return
        self.complete_event.set()
        if any(isinstance(r, Exception) for r in self._result):
            self.status = 'ERROR'
        else:
            self.status = 'COMPLETED'

    def get_results(self) -> list[Any | Exception]:
        """
        Get results from all threads in the group.

        :return: A list of results from each thread.
        :rtype: list[Any]
        """
        for thread in self._threads:
            if thread.status == 'RUNNING':
                thread.join()

        return self._result

    def join(self):
        self.complete_event.wait()
