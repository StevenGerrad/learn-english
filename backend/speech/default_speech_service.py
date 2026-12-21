"""语音合成服务默认实现：优先级并发调度 + 内存 LRU + 单词持久化 + 3 秒超时控制。"""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
import itertools
import queue
import threading

from backend.common.errors import ExternalServiceError, SpeechTimeoutError, ValidationError
from backend.common.logging import get_logger, reset_trace_id, set_trace_id
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult
from backend.speech.speech_service import SpeechEngine
from backend.speech.word_persistence_policy import extract_persistable_word
from backend.storage.word_audio_repository import WordAudioRepository

_LOGGER = get_logger(__name__)

#: 用户主动点击优先级（最高，可插队至所有尚未开始的预热任务之前）
_PRIORITY_INTERACTIVE = 0
#: 卡片流式后台预热优先级（严格按卡片内容出现顺序排队）
_PRIORITY_PREFETCH = 1


@dataclass
class _SynthesisTask:
    """内部并发调度任务单元，支持 Single-flight 共享与幂等认领。"""

    #: 缓存主键 ``(normalized_text, accent, speed)``
    cache_key: tuple[str, str, float]
    #: 语音合成参数
    param: SpeakParam
    #: 关联链路追踪标识
    trace_id: str
    #: 共享的结果 Future
    future: Future[SpeechAudioResult]
    #: 所属卡片代际编号（仅对预热任务生效，``None`` 表示用户主动点击不可作废）
    generation: int | None = None
    #: 原子认领状态，确保同一任务即使被提升为高优先级也仅执行一次
    claimed: bool = False
    #: 保护 claimed 状态的任务锁
    claim_lock: threading.Lock = field(default_factory=threading.Lock)

    def try_claim(self) -> bool:
        """尝试认领执行权，防止被提升优先级的重复入队项执行两次。

        :returns: 成功抢占执行权返回 ``True``，已被其他 Worker 认领返回 ``False``。
        """
        with self.claim_lock:
            if self.claimed:
                return False
            self.claimed = True
            return True


class DefaultSpeechService:
    """语音合成服务默认实现，遵守 :class:`SpeechService` 协议。

    核心调度与缓存机制：
    1. **三层查找**：进程内存 LRU 缓存 → 单词本地磁盘持久化 → 优先级 Worker 池合成；
    2. **固定并发 + 两级优先级队列**：默认 3 并发（适配 6 核 CPU 每任务 2 核），
       用户主动点击（优先级 0）优先于卡片后台预热（优先级 1，按出现顺序出队）；
    3. **新卡片作废旧预热**：切换新卡片时旧卡片尚未开始的预热任务自动跳过；
    4. **Single-flight + 3 秒超时**：并发请求共享同一 ``Future``，等待超过超时阈值则抛出
       :class:`SpeechTimeoutError` 并记录日志，且后台完成后仍会写入缓存。
    """

    def __init__(
        self,
        primary_engine: SpeechEngine,
        *,
        fallback_engine: SpeechEngine | None = None,
        lru_cache_size: int = 64,
        word_repository: WordAudioRepository | None = None,
        max_concurrency: int = 3,
        request_timeout_seconds: float = 3.0,
        persist_workers: int = 2,
    ) -> None:
        """初始化语音合成服务与优先级 Worker 调度池。

        :param primary_engine: 首选语音合成引擎（默认本地 Kokoro）。
        :param fallback_engine: 可选兜底语音引擎，默认 ``None``。
        :param lru_cache_size: 进程内存 LRU 缓存容量上限（``0`` 表示禁用缓存）。
        :param word_repository: 可选存储层单词音频仓储接口（仅持久化单个英文单词）。
        :param max_concurrency: 最大并发合成 Worker 数（默认 ``3``）。
        :param request_timeout_seconds: 用户主动点击的默认阻塞超时秒数（默认 ``3.0``）。
        :param persist_workers: 异步写盘线程池最大并发数。
        """
        #: 首选语音合成引擎
        self._primary_engine = primary_engine
        #: 兜底语音合成引擎
        self._fallback_engine = fallback_engine
        #: 内存 LRU 缓存最大条数
        self._lru_cache_size = max(0, lru_cache_size)
        #: 存储层单词音频持久化仓储
        self._word_repository = word_repository
        #: 最大并发合成 Worker 数
        self._max_concurrency = max(1, max_concurrency)
        #: 默认请求等待超时时间（秒）
        self._request_timeout_seconds = max(0.1, request_timeout_seconds)
        #: 按 (规范化文本, 口音, 语速) 索引的内存 LRU 缓存
        self._cache: OrderedDict[tuple[str, str, float], SpeechAudioResult] = OrderedDict()
        #: 正在排队或合成中的 Single-flight 任务映射
        self._inflight: dict[tuple[str, str, float], _SynthesisTask] = {}
        #: 保护 LRU 缓存、_inflight 与 _card_generation 的线程锁
        self._lock = threading.Lock()
        #: 当前活跃卡片代际编号（每开启新卡片自增 1）
        self._card_generation: int = 0
        #: 严格单调递增的队列序号（用于打破同优先级平局）
        self._seq_counter = itertools.count(1)
        #: 优先级任务队列，元素为 ``(priority, order_key, seq, task)``
        self._task_queue: queue.PriorityQueue[tuple[int, int, int, _SynthesisTask | None]] = (
            queue.PriorityQueue()
        )
        #: 后台异步落盘线程池
        self._persist_pool = ThreadPoolExecutor(
            max_workers=max(1, persist_workers),
            thread_name_prefix="speech-persist",
        )
        #: 固定数量的语音合成 Worker 守护线程列表
        self._workers: list[threading.Thread] = []
        for idx in range(self._max_concurrency):
            worker = threading.Thread(
                target=self._worker_loop,
                name=f"speech-worker-{idx + 1}",
                daemon=True,
            )
            worker.start()
            self._workers.append(worker)

    def begin_card_generation(self) -> int:
        """递增当前卡片代际编号，自动作废上一张卡片仍在排队中的预热任务。

        :returns: 新的卡片代际编号。
        """
        with self._lock:
            self._card_generation += 1
            return self._card_generation

    def _get_memory_cached(self, key: tuple[str, str, float], trace_id: str) -> SpeechAudioResult | None:
        """尝试从内存 LRU 缓存读取音频结果并刷新访问顺序。

        :param key: 缓存键 ``(text, accent, speed)``。
        :param trace_id: 当前请求链路标识。
        :returns: 命中时返回标记 ``cache_hit=True`` 的副本；未命中返回 ``None``。
        """
        if self._lru_cache_size == 0:
            return None

        with self._lock:
            cached = self._cache.get(key)
            if cached is None:
                return None
            self._cache.move_to_end(key)
            return SpeechAudioResult(
                audio_bytes=cached.audio_bytes,
                media_type=cached.media_type,
                engine=cached.engine,
                cache_hit=True,
                trace_id=trace_id,
            )

    def _put_memory_cached(self, key: tuple[str, str, float], result: SpeechAudioResult) -> None:
        """将合成结果写入内存 LRU 缓存并在超出上限时淘汰最旧条目。

        :param key: 缓存键 ``(text, accent, speed)``。
        :param result: 引擎新合成的音频结果。
        """
        if self._lru_cache_size == 0:
            return

        with self._lock:
            self._cache[key] = result
            self._cache.move_to_end(key)
            while len(self._cache) > self._lru_cache_size:
                self._cache.popitem(last=False)

    def _try_load_word_from_disk(
        self,
        normalized_text: str,
        accent: str,
        speed: float,
        trace_id: str,
    ) -> SpeechAudioResult | None:
        """当文本为单个英文单词且默认语速时，尝试从本地磁盘读取持久化音频。

        :param normalized_text: 去除首尾空白后的文本。
        :param accent: 朗读口音。
        :param speed: 语速倍率。
        :param trace_id: 当前请求链路标识。
        :returns: 命中磁盘持久化时返回结果对象；否则返回 ``None``。
        """
        if self._word_repository is None or abs(speed - 1.0) > 1e-6:
            return None
        word = extract_persistable_word(normalized_text)
        if word is None:
            return None

        stored = self._word_repository.load(word, accent)
        if stored is None:
            return None

        result = SpeechAudioResult(
            audio_bytes=stored.audio_bytes,
            media_type=stored.media_type,
            engine="disk",
            cache_hit=True,
            trace_id=trace_id,
        )
        self._put_memory_cached((normalized_text, accent, speed), result)
        return result

    def _schedule_word_persist(
        self,
        normalized_text: str,
        accent: str,
        speed: float,
        result: SpeechAudioResult,
    ) -> None:
        """若文本为单个英文单词，在后台线程池异步写入磁盘持久化目录。

        :param normalized_text: 去除首尾空白后的文本。
        :param accent: 朗读口音。
        :param speed: 语速倍率。
        :param result: 新合成的音频结果。
        """
        if self._word_repository is None or abs(speed - 1.0) > 1e-6:
            return
        word = extract_persistable_word(normalized_text)
        if word is None:
            return

        repo = self._word_repository

        def _persist_task() -> None:
            """执行单次单词音频原子写盘任务。"""
            try:
                path = repo.save(word, accent, result.audio_bytes, result.media_type)
                _LOGGER.debug("单词音频已异步持久化: word=%s, path=%s", word, path)
            except Exception:
                _LOGGER.warning("单词音频异步持久化失败: word=%s", word, exc_info=True)

        self._persist_pool.submit(_persist_task)

    def _run_engine_synthesis(self, param: SpeakParam, trace_id: str) -> SpeechAudioResult:
        """按主力引擎 -> 兜底引擎顺序执行实际语音合成。

        :param param: 语音合成请求参数。
        :param trace_id: 链路追踪标识。
        :returns: 合成得到的音频结果。
        :raises ExternalServiceError: 当主力引擎与兜底引擎均不可用时抛出。
        """
        try:
            return self._primary_engine.synthesize(param, trace_id=trace_id)
        except ExternalServiceError as primary_exc:
            if self._fallback_engine is None:
                raise
            _LOGGER.warning(
                "主力语音引擎 %s 不可用（%s），自动降级至 %s",
                self._primary_engine.name,
                primary_exc,
                self._fallback_engine.name,
            )
            return self._fallback_engine.synthesize(param, trace_id=trace_id)

    def _execute_task(self, task: _SynthesisTask) -> None:
        """在 Worker 线程中执行单个已认领的合成任务并回填缓存与 ``Future``。

        :param task: 已通过 ``try_claim()`` 认领的合成任务。
        """
        resolved_trace_id, token = set_trace_id(task.trace_id)
        try:
            normalized_text, accent, speed = task.cache_key
            raw_result = self._run_engine_synthesis(task.param, resolved_trace_id)
            final_result = SpeechAudioResult(
                audio_bytes=raw_result.audio_bytes,
                media_type=raw_result.media_type,
                engine=raw_result.engine,
                cache_hit=False,
                trace_id=resolved_trace_id,
            )
            self._put_memory_cached(task.cache_key, final_result)
            self._schedule_word_persist(normalized_text, accent, speed, final_result)
            if not task.future.done():
                task.future.set_result(final_result)
            _LOGGER.info(
                "语音合成完成: engine=%s, accent=%s, bytes=%d",
                final_result.engine,
                accent,
                len(final_result.audio_bytes),
            )
        except BaseException as exc:
            if not task.future.done():
                task.future.set_exception(exc)
        finally:
            with self._lock:
                if self._inflight.get(task.cache_key) is task:
                    self._inflight.pop(task.cache_key, None)
            reset_trace_id(token)

    def _worker_loop(self) -> None:
        """优先级队列消费线程主循环。"""
        while True:
            priority, _order_key, _seq, task = self._task_queue.get()
            if task is None:
                self._task_queue.task_done()
                return
            try:
                # 丢弃已过时的旧卡片后台预热任务，避免挤占新卡片并发槽位
                if priority == _PRIORITY_PREFETCH and task.generation is not None:
                    with self._lock:
                        is_stale = task.generation < self._card_generation
                    if is_stale:
                        if task.try_claim():
                            with self._lock:
                                if self._inflight.get(task.cache_key) is task:
                                    self._inflight.pop(task.cache_key, None)
                            if not task.future.done():
                                task.future.cancel()
                        continue

                if not task.try_claim():
                    continue
                self._execute_task(task)
            finally:
                self._task_queue.task_done()

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> SpeechAudioResult:
        """以最高优先级将英文单词或例句合成为可播放的音频流，支持阻塞等待与 3 秒超时。

        :param param: 语音合成请求参数。
        :param trace_id: 调用方透传的链路追踪标识；为 ``None`` 时自动生成。
        :param timeout_seconds: 最长阻塞等待超时秒数；为 ``None`` 时使用服务默认值。
        :returns: 合成音频结果（包含实际引擎名与是否命中缓存标记）。
        :raises ValidationError: 当 ``param`` 校验不通过时抛出。
        :raises SpeechTimeoutError: 当等待合成超过超时时间时抛出。
        :raises ExternalServiceError: 当语音引擎不可用时抛出。
        """
        param.validate()
        resolved_timeout = (
            self._request_timeout_seconds if timeout_seconds is None else max(0.05, timeout_seconds)
        )
        resolved_trace_id, token = set_trace_id(trace_id)
        try:
            normalized_text = param.text.strip()
            cache_key = (normalized_text, param.accent, param.speed)

            # 1. 优先命中进程内存 LRU 缓存
            mem_cached = self._get_memory_cached(cache_key, resolved_trace_id)
            if mem_cached is not None:
                _LOGGER.info(
                    "语音合成命中内存缓存: engine=%s, accent=%s, text_len=%d",
                    mem_cached.engine,
                    param.accent,
                    len(normalized_text),
                )
                return mem_cached

            # 2. 若为单个单词，尝试命中本地磁盘持久化音频
            disk_cached = self._try_load_word_from_disk(
                normalized_text,
                param.accent,
                param.speed,
                resolved_trace_id,
            )
            if disk_cached is not None:
                _LOGGER.info(
                    "语音合成命中单词磁盘持久化: accent=%s, text=%s",
                    param.accent,
                    normalized_text,
                )
                return disk_cached

            # 3. Single-flight 共享 + 优先级插队：若已在队列中等待，则投递一条高优唤醒项抢先执行
            reused = False
            with self._lock:
                task = self._inflight.get(cache_key)
                if task is None:
                    task = _SynthesisTask(
                        cache_key=cache_key,
                        param=param,
                        trace_id=resolved_trace_id,
                        future=Future(),
                        generation=None,
                    )
                    self._inflight[cache_key] = task
                    self._task_queue.put(
                        (_PRIORITY_INTERACTIVE, 0, next(self._seq_counter), task)
                    )
                else:
                    reused = True
                    # 将已排队的后台任务提升至最高优先级（Worker 会通过 try_claim 保证仅执行一次）
                    task.generation = None
                    if not task.claimed:
                        self._task_queue.put(
                            (_PRIORITY_INTERACTIVE, 0, next(self._seq_counter), task)
                        )

            try:
                result = task.future.result(timeout=resolved_timeout)
            except FutureTimeoutError as exc:
                _LOGGER.warning(
                    "语音合成等待超时（%.1fs）: accent=%s, text=%s",
                    resolved_timeout,
                    param.accent,
                    normalized_text[:40],
                )
                raise SpeechTimeoutError(
                    f"读音生成超时（超过 {resolved_timeout:.0f} 秒），请稍后重试。"
                ) from exc

            return SpeechAudioResult(
                audio_bytes=result.audio_bytes,
                media_type=result.media_type,
                engine=result.engine,
                cache_hit=reused,
                trace_id=resolved_trace_id,
            )
        finally:
            reset_trace_id(token)

    def prefetch_async(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
        order: int = 0,
        generation: int | None = None,
    ) -> None:
        """按卡片中出现的先后顺序将预热任务投入优先级队列；已命中缓存或在途则直接跳过。

        :param param: 语音合成请求参数。
        :param trace_id: 链路追踪标识。
        :param order: 当前词句在卡片中的出现次序（越小越优先合成）。
        :param generation: 所属卡片代际编号。
        """
        try:
            param.validate()
        except ValidationError:
            return

        normalized_text = param.text.strip()
        cache_key = (normalized_text, param.accent, param.speed)
        resolved_trace_id = trace_id or "-"

        if self._get_memory_cached(cache_key, resolved_trace_id) is not None:
            return
        if self._try_load_word_from_disk(
            normalized_text,
            param.accent,
            param.speed,
            resolved_trace_id,
        ) is not None:
            return

        with self._lock:
            if cache_key in self._inflight:
                return
            active_gen = self._card_generation if generation is None else generation
            task = _SynthesisTask(
                cache_key=cache_key,
                param=param,
                trace_id=resolved_trace_id,
                future=Future(),
                generation=active_gen,
            )
            self._inflight[cache_key] = task
            self._task_queue.put(
                (_PRIORITY_PREFETCH, max(0, order), next(self._seq_counter), task)
            )

    def wait_idle(self) -> None:
        """等待当前所有已入队的语音合成与异步落盘任务完成（主要用于单元测试）。"""
        self._task_queue.join()
        self._persist_pool.shutdown(wait=True)
