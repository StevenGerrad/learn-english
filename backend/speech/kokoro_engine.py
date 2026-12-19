"""基于 Kokoro-ONNX 的本地离线神经语音合成引擎。"""

from __future__ import annotations

from array import array
from collections.abc import Sequence
import io
from pathlib import Path
import threading
from typing import Any
import wave

from backend.common.errors import ExternalServiceError
from backend.common.logging import get_logger
from backend.speech.dto.speech_service_dto import SpeakParam, SpeechAudioResult

_LOGGER = get_logger(__name__)

#: 支持自动识别的 Kokoro ONNX 模型文件名（按默认优先级排列）
_MODEL_CANDIDATES = (
    "kokoro-v1.0.onnx",
    "kokoro-v1.0.int8.onnx",
    "kokoro-v1.0.fp16.onnx",
)

#: 口音到 Kokoro 预置音色的默认映射
_ACCENT_VOICE_MAP = {
    "us": "af_heart",
    "uk": "bf_emma",
}


def encode_pcm_to_wav(samples: Sequence[float], sample_rate: int = 24000) -> bytes:
    """将归一化浮点音频采样序列编码为 16-bit 单声道 WAV 字节流。

    使用 Python 标准库完成编码，避免引入额外的 ``soundfile`` 系统依赖。

    :param samples: 取值范围建议在 ``[-1.0, 1.0]`` 的浮点音频采样序列。
    :param sample_rate: 采样率（单位：Hz，默认 ``24000``）。
    :returns: 完整 WAV 格式音频字节流。
    :raises ExternalServiceError: 当采样序列为空或采样率非法时抛出。
    """
    if len(samples) == 0:
        raise ExternalServiceError("Kokoro 引擎未生成任何音频采样数据。")
    if sample_rate <= 0:
        raise ExternalServiceError(f"非法采样率: {sample_rate}")

    # 将 [-1.0, 1.0] 浮点样本限幅并线性量化为有符号 16 位整型 PCM
    pcm = array("h")
    for raw_sample in samples:
        clamped = max(-1.0, min(1.0, float(raw_sample)))
        pcm.append(int(clamped * 32767))

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm.tobytes())
    return buffer.getvalue()


class KokoroSpeechEngine:
    """本地 Kokoro-ONNX 语音合成引擎适配器，实现 :class:`SpeechEngine` 协议。"""

    def __init__(self, model_dir: Path, *, intra_op_threads: int = 2) -> None:
        """初始化 Kokoro 本地语音引擎。

        :param model_dir: 存放 ``kokoro-v1.0.onnx`` 与 ``voices-v1.0.bin`` 的目录路径。
        :param intra_op_threads: 单次 ONNX 推理允许使用的 CPU 线程数上限。
        """
        #: Kokoro 模型权重目录路径
        self._model_dir = model_dir
        #: 单次 ONNX 推理线程数上限（适配多并发预热不抢爆核心）
        self._intra_op_threads = max(1, intra_op_threads)
        #: 延迟加载的 Kokoro 推理实例
        self._kokoro: Any = None
        #: 保护懒加载模型初始化的线程锁
        self._load_lock = threading.Lock()

    @property
    def name(self) -> str:
        """返回引擎名称标识。

        :returns: 固定返回 ``"kokoro"``。
        """
        return "kokoro"

    def _ensure_loaded(self) -> Any:
        """按需加载本地 Kokoro-ONNX 模型实例。

        :returns: 已初始化的 ``Kokoro`` 实例。
        :raises ExternalServiceError: 当未安装 ``kokoro-onnx`` 或模型文件缺失时抛出。
        """
        if self._kokoro is not None:
            return self._kokoro

        with self._load_lock:
            if self._kokoro is not None:
                return self._kokoro

            model_path = next(
                (self._model_dir / name for name in _MODEL_CANDIDATES if (self._model_dir / name).is_file()),
                self._model_dir / _MODEL_CANDIDATES[0],
            )
            voices_path = self._model_dir / "voices-v1.0.bin"
            if not model_path.exists() or not voices_path.exists():
                raise ExternalServiceError(
                    f"Kokoro 本地模型文件缺失，请确认 {self._model_dir} 下存在模型文件与 voices-v1.0.bin。"
                )

            try:
                import onnxruntime as ort
                from kokoro_onnx import Kokoro
            except ImportError as exc:
                raise ExternalServiceError(
                    "未安装 kokoro-onnx 可选依赖，无法启用本地 Kokoro 引擎。"
                ) from exc

            try:
                sess_options = ort.SessionOptions()
                sess_options.intra_op_num_threads = self._intra_op_threads
                sess_options.inter_op_num_threads = 1
                session = ort.InferenceSession(
                    str(model_path),
                    sess_options=sess_options,
                    providers=["CPUExecutionProvider"],
                )
                self._kokoro = Kokoro.from_session(session, str(voices_path))
            except Exception as exc:
                raise ExternalServiceError(f"加载 Kokoro 模型失败: {exc}") from exc

            _LOGGER.info(
                "已加载本地 Kokoro-ONNX 模型: dir=%s, intra_op_threads=%d",
                self._model_dir,
                self._intra_op_threads,
            )
            return self._kokoro

    def synthesize(
        self,
        param: SpeakParam,
        *,
        trace_id: str | None = None,
    ) -> SpeechAudioResult:
        """使用本地 Kokoro 模型将英文文本合成为 WAV 音频。

        :param param: 经过校验的语音合成请求参数。
        :param trace_id: 链路追踪标识。
        :returns: 包含 WAV 字节流与 ``audio/wav`` 类型的结果对象。
        :raises ExternalServiceError: 当依赖缺失、模型不可用或推理异常时抛出。
        """
        kokoro = self._ensure_loaded()
        voice = _ACCENT_VOICE_MAP.get(param.accent, "af_heart")
        lang = "en-gb" if param.accent == "uk" else "en-us"

        try:
            samples, sample_rate = kokoro.create(
                param.text.strip(),
                voice=voice,
                speed=param.speed,
                lang=lang,
            )
            wav_bytes = encode_pcm_to_wav(samples, int(sample_rate))
        except ExternalServiceError:
            raise
        except Exception as exc:
            _LOGGER.error("Kokoro 语音合成失败: %s", exc)
            raise ExternalServiceError(f"Kokoro 语音合成失败: {exc}") from exc

        return SpeechAudioResult(
            audio_bytes=wav_bytes,
            media_type="audio/wav",
            engine=self.name,
            cache_hit=False,
            trace_id=trace_id or "",
        )
