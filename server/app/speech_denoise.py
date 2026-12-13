"""Tầng 2 tách lời thoại: Khử nhạc nền giao hưởng còn sót, tiếng động phim (SFX)
và tạp âm khoảng nghỉ bằng DeepFilterNet3 (48 kHz full-band) + LSNR Speech Gate.

Chạy độc lập dưới dạng subprocess (`python -m app.speech_denoise <in.wav> <out.wav>`)
để có thể hủy tức thì và không giữ tài nguyên native trong tiến trình FastAPI chính.
"""

from __future__ import annotations

import ctypes
import os
import sys
import wave
from importlib.util import find_spec
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

TARGET_SR = 48_000
# Đã đo thực nghiệm bằng cross-correlation trên libdeepfilter (DFN3): trễ đúng 3 frame (1440 mẫu @ 48kHz)
_LOOKAHEAD_FRAMES = 3
_WARMUP_FRAMES = 10


def dfn_available() -> bool:
    try:
        return find_spec("deepfilternet_slim") is not None
    except Exception:  # noqa: BLE001
        return False


def _bind_libdf():
    import deepfilternet_slim as dfn

    lib = dfn.load_library()
    lib.df_create.argtypes = [ctypes.c_char_p, ctypes.c_float, ctypes.c_char_p]
    lib.df_create.restype = ctypes.c_void_p

    lib.df_get_frame_length.argtypes = [ctypes.c_void_p]
    lib.df_get_frame_length.restype = ctypes.c_size_t

    lib.df_set_post_filter_beta.argtypes = [ctypes.c_void_p, ctypes.c_float]
    lib.df_set_post_filter_beta.restype = None

    lib.df_process_frame.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_float),
    ]
    lib.df_process_frame.restype = ctypes.c_float

    lib.df_free.argtypes = [ctypes.c_void_p]
    lib.df_free.restype = None
    return lib, os.fspath(dfn.model_path()).encode("utf-8")


def _smooth_snr_gate(snrs: np.ndarray, flen: int, total_samples: int) -> np.ndarray:
    """Tạo đường bao (envelope) mở cổng mượt dựa trên chỉ số LSNR (dB) của từng frame 10ms.

    - Giữ nguyên 100% âm lượng khi LSNR >= 0 dB (có giọng người, kể cả âm cuối nhỏ).
    - Hạ mượt về 0 khi LSNR <= -12 dB (khoảng nghỉ chỉ còn nhạc nền / tiếng gió / SFX).
    - Mở sớm 60ms trước phụ âm đầu và giữ 100ms sau âm cuối để câu thoại tự nhiên, không cụt chữ.
    """
    if len(snrs) == 0 or total_samples == 0:
        return np.ones(total_samples, dtype=np.float32)

    raw_gate = np.clip((snrs - (-12.0)) / 12.0, 0.0, 1.0)
    pre_open = 6    # 60ms trước khi vào chữ
    hangover = 10   # 100ms ngân tự nhiên sau chữ
    win_size = pre_open + hangover + 1
    padded = np.pad(raw_gate, (hangover, pre_open), mode="edge")
    dilated = sliding_window_view(padded, win_size).max(axis=-1)

    # Làm trơn bằng cửa sổ Hann 11 frame (110ms) để triệt tiêu hoàn toàn tiếng click/pumping
    hann = np.hanning(11).astype(np.float32)
    hann /= hann.sum()
    smoothed = np.convolve(np.pad(dilated, (5, 5), mode="edge"), hann, mode="valid")

    centers = np.arange(len(smoothed), dtype=np.float32) * flen + (flen * 0.5)
    sample_idx = np.arange(total_samples, dtype=np.float32)
    return np.interp(sample_idx, centers, smoothed).astype(np.float32)


def denoise_wav_48k(
    input_wav: Path,
    output_wav: Path,
    *,
    atten_lim_db: float = 100.0,
    post_filter_beta: float = 0.03,
) -> Path:
    """Lọc sạch nhạc nền còn sót & tiếng ồn từ file WAV 48kHz PCM 16-bit."""
    with wave.open(str(input_wav), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)

    if sampwidth != 2:
        raise ValueError(f"Chỉ hỗ trợ WAV PCM 16-bit (nhận sampwidth={sampwidth})")
    if sample_rate != TARGET_SR:
        raise ValueError(f"DeepFilterNet3 yêu cầu {TARGET_SR} Hz (nhận {sample_rate} Hz)")

    samples = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        reshaped = samples.reshape(-1, n_channels)
        channels = [reshaped[:, idx] for idx in range(n_channels)]
        # Nếu nguồn gốc là mono được nhân đôi thành 2 kênh giống hệt nhau, chỉ xử lý 1 lần
        if n_channels == 2 and float(np.max(np.abs(channels[0] - channels[1]))) < 1e-3:
            channels = [channels[0]]
    else:
        channels = [samples]

    orig_len = len(channels[0]) if channels else 0
    if orig_len == 0:
        with wave.open(str(output_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SR)
            wf.writeframes(b"")
        return output_wav

    lib, model_bytes = _bind_libdf()
    cleaned_channels: list[np.ndarray] = []
    channel_snrs: list[np.ndarray] = []
    flen = 480

    for ch_data in channels:
        state = lib.df_create(model_bytes, ctypes.c_float(atten_lim_db), b"error")
        if not state:
            raise RuntimeError("Không khởi tạo được trạng thái DeepFilterNet3 (df_create)")
        try:
            flen = int(lib.df_get_frame_length(state))
            if post_filter_beta > 0:
                lib.df_set_post_filter_beta(state, ctypes.c_float(post_filter_beta))

            warmup = flen * _WARMUP_FRAMES
            tail = flen * (_LOOKAHEAD_FRAMES + 4)
            pad_in = np.pad(ch_data, (warmup, tail)).astype(np.float32, copy=False)
            rem = len(pad_in) % flen
            if rem:
                pad_in = np.pad(pad_in, (0, flen - rem))
            pad_in = np.ascontiguousarray(pad_in, dtype=np.float32)

            total_blocks = len(pad_in) // flen
            pad_out = np.empty_like(pad_in)
            snrs = np.empty(total_blocks, dtype=np.float32)
            out_buf = np.empty(flen, dtype=np.float32)
            out_ptr = out_buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float))

            for idx in range(total_blocks):
                off = idx * flen
                in_view = pad_in[off : off + flen]
                in_ptr = in_view.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
                snrs[idx] = lib.df_process_frame(state, in_ptr, out_ptr)
                pad_out[off : off + flen] = out_buf

            start_sample = (_WARMUP_FRAMES + _LOOKAHEAD_FRAMES) * flen
            cleaned_channels.append(pad_out[start_sample : start_sample + orig_len])

            start_frame = _WARMUP_FRAMES + _LOOKAHEAD_FRAMES
            n_orig_frames = int(np.ceil(orig_len / flen))
            channel_snrs.append(snrs[start_frame : start_frame + n_orig_frames])
        finally:
            lib.df_free(state)

    # Dùng max LSNR giữa các kênh stereo để giữ nguyên cân bằng không gian trái-phải
    joint_snrs = np.maximum.reduce(channel_snrs) if len(channel_snrs) > 1 else channel_snrs[0]
    gate = _smooth_snr_gate(joint_snrs, flen, orig_len)
    gated_channels = [ch * gate for ch in cleaned_channels]

    if len(gated_channels) == 1:
        merged = np.clip(gated_channels[0], -1.0, 1.0)
        out_ch = 1
    else:
        merged = np.clip(np.stack(gated_channels, axis=1).reshape(-1), -1.0, 1.0)
        out_ch = len(gated_channels)

    pcm16 = (merged * 32767.0).astype(np.int16)
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(out_ch)
        wf.setsampwidth(2)
        wf.setframerate(TARGET_SR)
        wf.writeframes(pcm16.tobytes())
    return output_wav


def _main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: python -m app.speech_denoise <input_48k.wav> <output_48k.wav>", file=sys.stderr)
        return 2
    in_path = Path(argv[1])
    out_path = Path(argv[2])
    denoise_wav_48k(in_path, out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
