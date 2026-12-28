"""Pure NumPy/SciPy ports of the librosa routines used by ``sc_engine.timing``.

The local/server pipeline runs ``librosa.onset.onset_strength``,
``librosa.beat.beat_track`` (Ellis dynamic-programming beat tracker with the
autocorrelation-tempogram tempo estimate), ``librosa.effects.harmonic`` and
``librosa.feature.chroma_cqt``. librosa itself depends on numba, llvmlite and
scikit-learn (~125 MB) and JIT-compiles its kernels at run time, which on a
read-only serverless filesystem means a multi-second recompile on every cold
start. The functions below follow the librosa 1.0 implementations step by step,
including the float32 accumulation points, so the hosted pipeline produces the
same onset envelope, tempo, beat grid and chroma as the local pipeline without
shipping librosa.

librosa is Copyright (c) the librosa developers, ISC License. Only the code
paths exercised by ``sc_engine.timing.analyze_timing`` (and ``sc_engine.acoustics.
denoise_audio``) are ported; behaviour outside that contract is not guaranteed.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import scipy.fft
import scipy.signal
import soxr
from scipy.ndimage import median_filter
from scipy.sparse import csr_array, sparray

__all__ = [
    "stft",
    "istft",
    "onset_strength",
    "beat_track",
    "chroma_cqt",
    "harmonic",
]

# librosa.filters.WINDOW_BANDWIDTHS["hann"]
_HANN_BANDWIDTH = 1.50018310546875
_TINY32 = float(np.finfo(np.float32).tiny)
_TINY64 = float(np.finfo(np.float64).tiny)


# ---------------------------------------------------------------------------
# Framing / windowing / STFT
# ---------------------------------------------------------------------------


def _window(window: str | np.ndarray, n: int) -> np.ndarray:
    if isinstance(window, str):
        return scipy.signal.get_window(window, n, fftbins=True)
    return np.asarray(window, dtype=np.float64)


def _frame(x: np.ndarray, frame_length: int, hop_length: int) -> np.ndarray:
    """librosa.util.frame for 1-D input: a read-only view shaped (frame_length, n_frames)."""
    if x.shape[-1] < frame_length:
        raise ValueError(f"Input is too short (n={x.shape[-1]}) for frame_length={frame_length}")
    n = 1 + (x.shape[-1] - frame_length) // hop_length
    stride = x.strides[-1]
    return np.lib.stride_tricks.as_strided(
        x, shape=(frame_length, n), strides=(stride, stride * hop_length), writeable=False
    )


def stft(
    y: np.ndarray,
    *,
    n_fft: int = 2048,
    hop_length: int = 512,
    window: str | np.ndarray = "hann",
) -> np.ndarray:
    """``librosa.stft(y, center=True, pad_mode="constant")`` -> (1 + n_fft // 2, 1 + len(y) // hop).

    librosa's optimised centred framing is equivalent to zero-padding n_fft // 2 samples on
    both sides; the output precision follows the input (float32 -> complex64)."""
    y = np.ascontiguousarray(np.asarray(y))
    if not np.issubdtype(y.dtype, np.floating):
        raise ValueError("Audio data must be floating-point")
    win = _window(window, n_fft)
    padded = np.pad(y, (n_fft // 2, n_fft // 2), mode="constant")
    frames = _frame(padded, n_fft, hop_length)
    spectrum = scipy.fft.rfft(win[:, None] * frames, axis=0)
    return spectrum.astype(np.complex64 if y.dtype == np.float32 else np.complex128)


def _overlap_add(y: np.ndarray, ytmp: np.ndarray, hop_length: int) -> None:
    """librosa.core.spectrum.__overlap_add: float32 target += float64 frames, in frame order."""
    n_fft = ytmp.shape[-2]
    for frame in range(ytmp.shape[-1]):
        sample = frame * hop_length
        n = n_fft
        if n > y.shape[-1] - sample:
            n = y.shape[-1] - sample
        y[sample : sample + n] += ytmp[:n, frame]


def _window_sumsquare(n_frames: int, n_fft: int, hop_length: int, window: str | np.ndarray, *, dtype=np.float32) -> np.ndarray:
    """librosa.filters.window_sumsquare(window, n_frames, win_length=None, n_fft, hop_length, dtype)."""
    n = n_fft + hop_length * (n_frames - 1)
    x = np.zeros(n, dtype=dtype)
    win_sq = _window(window, n_fft) ** 2
    for i in range(n_frames):
        sample = i * hop_length
        x[sample : min(n, sample + n_fft)] += win_sq[: max(0, min(n_fft, n - sample))]
    return x


def istft(
    stft_matrix: np.ndarray,
    *,
    n_fft: int = 2048,
    hop_length: int = 512,
    window: str | np.ndarray = "hann",
    length: int,
    dtype: np.dtype | None = None,
) -> np.ndarray:
    """``librosa.istft(stft_matrix, n_fft, hop_length, window, center=True, length, dtype)``.

    ``dtype=None`` follows librosa's default (the real counterpart of the input precision)."""
    if dtype is None:
        dtype = np.float32 if stft_matrix.dtype == np.complex64 else np.float64
    ifft_window = _window(window, n_fft)
    padded_length = length + 2 * (n_fft // 2)
    n_frames = min(stft_matrix.shape[-1], int(np.ceil(padded_length / hop_length)))
    y = np.zeros(length, dtype=dtype)
    start_frame = int(np.ceil(n_fft // 2 / hop_length))
    ytmp = ifft_window[:, None] * scipy.fft.irfft(stft_matrix[:, :start_frame], n=n_fft, axis=0)
    head_len = n_fft + hop_length * (start_frame - 1)
    head_buffer = np.zeros(head_len, dtype=dtype)
    _overlap_add(head_buffer, ytmp, hop_length)
    if y.shape[-1] < head_len - n_fft // 2:
        y[...] = head_buffer[n_fft // 2 : y.shape[-1] + n_fft // 2]
    else:
        y[: head_len - n_fft // 2] = head_buffer[n_fft // 2 :]
    offset = start_frame * hop_length - n_fft // 2
    ytmp = ifft_window[:, None] * scipy.fft.irfft(stft_matrix[:, start_frame:n_frames], n=n_fft, axis=0)
    _overlap_add(y[offset:], ytmp, hop_length)
    wsum = _window_sumsquare(n_frames, n_fft, hop_length, window, dtype=dtype)[n_fft // 2 :]
    if len(wsum) > y.shape[-1]:
        wsum = wsum[: y.shape[-1]]
    elif len(wsum) < y.shape[-1]:
        wsum = np.pad(wsum, (0, y.shape[-1] - len(wsum)))
    nonzero = wsum > np.finfo(dtype).tiny
    y[nonzero] /= wsum[nonzero]
    return y


# ---------------------------------------------------------------------------
# Onset strength (librosa.onset.onset_strength with default arguments)
# ---------------------------------------------------------------------------


def _hz_to_mel(frequencies: Any) -> Any:
    frequencies = np.asanyarray(frequencies)[()]
    f_min = 0.0
    f_sp = 200.0 / 3
    mels = (frequencies - f_min) / f_sp
    min_log_hz = 1000.0
    min_log_mel = (min_log_hz - f_min) / f_sp
    logstep = np.log(6.4) / 27.0
    if frequencies.ndim:
        log_t = frequencies >= min_log_hz
        mels[log_t] = min_log_mel + np.log(frequencies[log_t] / min_log_hz) / logstep
    elif frequencies >= min_log_hz:
        mels = min_log_mel + np.log(frequencies / min_log_hz) / logstep
    return mels


def _mel_to_hz(mels: Any) -> Any:
    mels = np.asanyarray(mels)[()]
    f_min = 0.0
    f_sp = 200.0 / 3
    freqs = f_min + f_sp * mels
    min_log_hz = 1000.0
    min_log_mel = (min_log_hz - f_min) / f_sp
    logstep = np.log(6.4) / 27.0
    if mels.ndim:
        log_t = mels >= min_log_mel
        freqs[log_t] = min_log_hz * np.exp(logstep * (mels[log_t] - min_log_mel))
    elif mels >= min_log_mel:
        freqs = min_log_hz * np.exp(logstep * (mels - min_log_mel))
    return freqs


def _mel_frequencies(n_mels: int, *, fmin: float, fmax: float) -> np.ndarray:
    min_mel = _hz_to_mel(fmin)
    max_mel = _hz_to_mel(fmax)
    mels = np.linspace(min_mel, max_mel, n_mels, dtype=np.float64)
    return _mel_to_hz(mels)


def _mel_filter(sr: float, n_fft: int, *, n_mels: int = 128, fmin: float = 0.0, fmax: float) -> np.ndarray:
    """librosa.filters.mel(sr, n_fft, n_mels, fmin, fmax, htk=False, norm="slaney", dtype=float32)."""
    weights = np.zeros((n_mels, 1 + n_fft // 2), dtype=np.float32)
    fftfreqs = np.arange(0, 1 + n_fft // 2, dtype=np.float64) * (sr / n_fft)
    mel_f = _mel_frequencies(n_mels + 2, fmin=fmin, fmax=fmax)
    fdiff = np.diff(mel_f)
    ramps = np.subtract.outer(mel_f, fftfreqs)
    for i in range(n_mels):
        lower = -ramps[i] / fdiff[i]
        upper = ramps[i + 2] / fdiff[i + 1]
        weights[i] = np.maximum(0, np.minimum(lower, upper))
    enorm = 2.0 / (mel_f[2 : n_mels + 2] - mel_f[:n_mels])
    weights *= enorm[:, np.newaxis]
    return weights


def _power_to_db(S: np.ndarray, *, ref: float = 1.0, amin: float = 1e-10, top_db: float | None = 80.0) -> np.ndarray:
    """librosa.power_to_db(S, ref=1.0, amin=1e-10, top_db=80.0)."""
    magnitude = np.asarray(S)
    log_spec: np.ndarray = np.asarray(np.maximum(amin, magnitude))
    np.log10(log_spec, out=log_spec)
    log_spec *= 10.0
    log_spec -= 10.0 * np.log10(np.maximum(amin, np.abs(ref)))
    if top_db is not None:
        np.maximum(log_spec, log_spec.max(axis=(-2, -1), keepdims=True) - top_db, out=log_spec)
    return log_spec[()]


def onset_strength(y: np.ndarray, *, sr: int = 22050, hop_length: int = 512, n_fft: int = 2048) -> np.ndarray:
    """``librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop_length)`` -> float32 envelope."""
    S = np.abs(stft(y, n_fft=n_fft, hop_length=hop_length))
    np.square(S, out=S)
    mel_basis = _mel_filter(sr, n_fft, fmax=0.5 * sr)
    S = np.einsum("...ft,mf->...mt", S, mel_basis, optimize=True)
    S = _power_to_db(S, top_db=80.0)
    onset_env = S[..., 1:] - S[..., :-1]
    onset_env = np.maximum(0.0, onset_env)
    # util.sync over one full-frequency slice: the mean over the mel axis.
    synced = np.empty((1, onset_env.shape[-1]), dtype=onset_env.dtype)
    synced[0] = np.mean(onset_env, axis=-2)
    pad_width = 1 + n_fft // (2 * hop_length)
    onset_env = np.pad(synced, ((0, 0), (int(pad_width), 0)), mode="constant")
    return onset_env[..., : S.shape[-1]][0]


# ---------------------------------------------------------------------------
# Tempo (librosa.feature.tempo) and beat tracking (librosa.beat.beat_track)
# ---------------------------------------------------------------------------


def _autocorrelate(y: np.ndarray, *, max_size: int) -> np.ndarray:
    """librosa.core.audio.autocorrelate(y, max_size, axis=0) for a real 2-D input."""
    n_pad = scipy.fft.next_fast_len(2 * y.shape[0] - 1, real=True)
    spec = scipy.fft.rfft(y, n=n_pad, axis=0)
    powspec = spec.real**2 + spec.imag**2
    autocorr = scipy.fft.irfft(powspec, n=n_pad, axis=0)
    return autocorr[:max_size]


def _tempogram(onset_envelope: np.ndarray, *, win_length: int) -> np.ndarray:
    ac_window = scipy.signal.get_window("hann", win_length, fftbins=True)
    n = onset_envelope.shape[-1]
    padded = np.pad(onset_envelope, (int(win_length // 2),) * 2, mode="linear_ramp", end_values=[0, 0])
    odf_frame = _frame(padded, win_length, 1)[..., :n]
    ac = _autocorrelate(odf_frame * ac_window[:, np.newaxis], max_size=win_length)
    # util.normalize(ac, norm=np.inf, axis=-2)
    length = np.max(np.abs(ac).astype(float), axis=0, keepdims=True)
    small = length < _TINY64
    length[small] = 1.0
    return ac / length


def _tempo_frequencies(n_bins: int, *, hop_length: int, sr: float) -> np.ndarray:
    bin_frequencies = np.zeros(int(n_bins), dtype=np.float64)
    bin_frequencies[0] = np.inf
    bin_frequencies[1:] = 60.0 * sr / (hop_length * np.arange(1.0, n_bins))
    return bin_frequencies


def tempo(
    onset_envelope: np.ndarray,
    *,
    sr: int = 22050,
    hop_length: int = 512,
    start_bpm: float = 120.0,
    std_bpm: float = 1.0,
    ac_size: float = 8.0,
    max_tempo: float | None = 320.0,
) -> float:
    """librosa.feature.tempo(onset_envelope=...) with the default log-normal tempo prior."""
    win_length = int(np.floor(ac_size * sr / hop_length))
    tg = np.mean(_tempogram(onset_envelope, win_length=win_length), axis=-1, keepdims=True)
    bpms = _tempo_frequencies(win_length, hop_length=hop_length, sr=sr)
    logprior = -0.5 * ((np.log2(bpms) - np.log2(start_bpm)) / std_bpm) ** 2
    if max_tempo is not None:
        max_idx = int(np.argmax(bpms < max_tempo))
        logprior[:max_idx] = -np.inf
    best_period = np.argmax(np.log1p(1e6 * tg) + logprior[:, np.newaxis], axis=-2)
    return float(np.take(bpms, best_period)[0])


def _normalize_onsets(onsets: np.ndarray) -> np.ndarray:
    norm = onsets.std(ddof=1, keepdims=True)
    return onsets / (norm + _TINY32)


def _beat_local_score(onset_envelope: np.ndarray, frames_per_beat: float) -> np.ndarray:
    """librosa.beat.__beat_local_score (static-tempo branch): same-mode convolution with a
    Gaussian window, accumulated in float32 exactly like the numba kernel."""
    n = len(onset_envelope)
    window = np.exp(-0.5 * (np.arange(-frames_per_beat, frames_per_beat + 1) * 32.0 / frames_per_beat) ** 2)
    half = len(window) // 2
    win_list = window.tolist()
    env_list = onset_envelope.tolist()
    localscore = np.empty(n, dtype=np.float32)
    f32 = np.float32
    for i in range(n):
        acc = np.float32(0.0)
        for k in range(max(0, i + half - n + 1), min(i + half, len(window))):
            acc = f32(acc + win_list[k] * env_list[i + half - k])
        localscore[i] = acc
    return localscore


def _beat_track_dp(localscore: np.ndarray, frames_per_beat: float, tightness: float) -> tuple[np.ndarray, np.ndarray]:
    """librosa.beat.__beat_track_dp for a single static tempo (float32 cumulative scores)."""
    n = len(localscore)
    score_thresh = 0.01 * localscore.max()
    first_beat = True
    backlink = np.empty(n, dtype=np.int32)
    cumscore = np.empty(n, dtype=np.float32)
    backlink[0] = -1
    cumscore[0] = localscore[0]
    f32 = np.float32
    log_fpb = np.log(frames_per_beat)
    ls = localscore.tolist()
    for i in range(n):
        score_i = ls[i]
        best_score = -np.inf
        beat_location = -1
        for loc in range(i - round(frames_per_beat / 2), int(i - 2 * frames_per_beat - 1), -1):
            if loc < 0:
                break
            score = float(cumscore[loc]) - tightness * (np.log(i - loc) - log_fpb) ** 2
            if score > best_score:
                best_score = score
                beat_location = loc
        if beat_location >= 0:
            cumscore[i] = f32(score_i + best_score)
        else:
            cumscore[i] = f32(score_i)
        if first_beat and score_i < score_thresh:
            backlink[i] = -1
        else:
            backlink[i] = beat_location
            first_beat = False
    return backlink, cumscore


def _localmax_1d(x: np.ndarray) -> np.ndarray:
    """librosa.util.localmax(x, axis=-1): x[i] > x[i-1] and x[i] >= x[i+1] (numba stencil,
    constant 0 padding at the leading edge; the last element is set explicitly by librosa)."""
    out = np.empty_like(x, dtype=bool)
    out[1:-1] = (x[:-2] < x[1:-1]) & (x[1:-1] >= x[2:])
    out[0] = (x[0] > 0.0) & (x[0] >= x[1])
    out[-1] = x[-1] > x[-2]
    return out


def _localmax_freq(S: np.ndarray) -> np.ndarray:
    """librosa.util.localmax(S, axis=-2) for a 2-D (frequency, time) spectrogram."""
    out = np.empty_like(S, dtype=bool)
    out[1:-1, :] = (S[:-2, :] < S[1:-1, :]) & (S[1:-1, :] >= S[2:, :])
    out[0, :] = (S[0, :] > 0.0) & (S[0, :] >= S[1, :])
    out[-1, :] = S[-1, :] > S[-2, :]
    return out


def _last_beat(cumscore: np.ndarray) -> int:
    mask = ~_localmax_1d(cumscore)
    medians = np.ma.median(np.ma.masked_array(data=cumscore, mask=mask), axis=-1)
    threshold = 0.5 * np.ma.getdata(medians)
    n = len(cumscore) - 1
    tail = n
    while n >= 0:
        if not mask[n] and cumscore[n] >= threshold:
            tail = n
            break
        n -= 1
    return tail


def _trim_beats(localscore: np.ndarray, beats: np.ndarray, trim: bool) -> np.ndarray:
    beats_trimmed = beats.copy()
    w = np.hanning(5)
    smooth_boe = np.convolve(localscore[beats], w)[len(w) // 2 : len(localscore) + len(w) // 2]
    threshold = 0.5 * ((smooth_boe**2).mean() ** 0.5) if trim else 0.0
    n = 0
    while localscore[n] <= threshold:
        beats_trimmed[n] = False
        n += 1
    n = len(localscore) - 1
    while localscore[n] <= threshold:
        beats_trimmed[n] = False
        n -= 1
    return beats_trimmed


def beat_track(
    onset_envelope: np.ndarray,
    *,
    sr: int = 22050,
    hop_length: int = 512,
    start_bpm: float = 120.0,
    tightness: float = 100,
    trim: bool = True,
    bpm: float | None = None,
) -> tuple[float, np.ndarray]:
    """librosa.beat.beat_track(onset_envelope=..., sr, hop_length) -> (tempo, beat frame indices)."""
    if not onset_envelope.any():
        return 0.0, np.array([], dtype=int)
    if bpm is None:
        bpm = tempo(onset_envelope, sr=sr, hop_length=hop_length, start_bpm=start_bpm)
    frames_per_beat = float(np.round(float(sr) / hop_length * 60.0 / bpm))
    localscore = _beat_local_score(_normalize_onsets(onset_envelope), frames_per_beat)
    backlink, cumscore = _beat_track_dp(localscore, frames_per_beat, float(tightness))
    tail = _last_beat(cumscore)
    beats = np.zeros_like(onset_envelope, dtype=bool)
    n = tail
    while n >= 0:
        beats[n] = True
        n = int(backlink[n])
    return float(bpm), np.flatnonzero(_trim_beats(localscore, beats, trim))


# ---------------------------------------------------------------------------
# Harmonic separation (librosa.effects.harmonic) and CQT chroma (librosa.feature.chroma_cqt)
# ---------------------------------------------------------------------------


def _softmask(X: np.ndarray, X_ref: np.ndarray, *, power: float = 1, split_zeros: bool = False) -> np.ndarray:
    """librosa.util.softmask(X, X_ref, power, split_zeros)."""
    dtype = X.dtype if np.issubdtype(X.dtype, np.floating) else np.float32
    Z = np.maximum(X, X_ref).astype(dtype)
    bad_idx = Z < np.finfo(dtype).tiny
    Z[bad_idx] = 1
    mask = (X / Z) ** power
    ref_mask = (X_ref / Z) ** power
    good_idx = ~bad_idx
    mask[good_idx] /= mask[good_idx] + ref_mask[good_idx]
    if split_zeros:
        mask[bad_idx] = 0.5
    else:
        mask[bad_idx] = 0.0
    return mask


def harmonic(y: np.ndarray, *, n_fft: int = 2048, hop_length: int = 512, kernel_size: int = 31) -> np.ndarray:
    """librosa.effects.harmonic(y): HPSS median-filter masks applied to the STFT, resynthesized."""
    D = stft(y, n_fft=n_fft, hop_length=hop_length)
    S = np.abs(D)
    phase = np.empty_like(D)
    zero_mask = S == 0
    np.divide(D.real, S, out=phase.real, where=~zero_mask)
    phase.real[zero_mask] = 1.0
    np.divide(D.imag, S, out=phase.imag, where=~zero_mask)
    phase.imag[zero_mask] = 0.0
    harm = np.empty_like(S)
    median_filter(S, size=(1, kernel_size), mode="reflect", output=harm)
    perc = np.empty_like(S)
    median_filter(S, size=(kernel_size, 1), mode="reflect", output=perc)
    mask_harm = _softmask(harm, perc, power=2.0, split_zeros=True)
    return istft(S * mask_harm * phase, n_fft=n_fft, hop_length=hop_length, length=y.shape[-1])


def _note_to_hz(note_midi: int) -> float:
    return 440.0 * 2.0 ** ((note_midi - 69.0) / 12.0)


def _hz_to_midi(frequencies: Any) -> Any:
    midi = 12 * (np.log2(np.asanyarray(frequencies)) - np.log2(440.0)) + 69
    return midi[()]


def _hz_to_octs(frequencies: Any) -> Any:
    octs = np.log2(np.asanyarray(frequencies) / (440.0 / 16))
    return octs[()]


def _piptrack(
    y: np.ndarray,
    *,
    sr: int,
    n_fft: int = 2048,
    hop_length: int = 512,
    fmin: float = 150.0,
    fmax: float = 4000.0,
    threshold: float = 0.1,
) -> tuple[np.ndarray, np.ndarray]:
    """librosa.core.pitch.piptrack(y=y, sr=sr) with default arguments (used for tuning estimation)."""
    S = np.abs(stft(y, n_fft=n_fft, hop_length=hop_length))
    fmax = min(fmax, float(sr) / 2)
    fft_freqs = np.arange(0, 1 + n_fft // 2, dtype=np.float64) * (sr / n_fft)
    freq_mask = (fmin <= fft_freqs) & (fft_freqs < fmax)
    if not np.any(freq_mask):
        return np.zeros_like(S), np.zeros_like(S)
    peaks = _localmax_freq(S)
    peaks &= freq_mask[:, np.newaxis]
    idx_cand = np.nonzero(peaks)
    if len(idx_cand[0]) == 0:
        return np.zeros_like(S), np.zeros_like(S)
    ref_value = np.expand_dims(threshold * np.max(S, axis=0), -2)
    ref_bc = np.broadcast_to(ref_value, S.shape)
    keep = S[idx_cand] > ref_bc[idx_cand]
    if not np.any(keep):
        return np.zeros_like(S), np.zeros_like(S)
    idx = tuple(i[keep] for i in idx_cand)
    k = idx[0]
    idx_plus = (k + 1,) + idx[1:]
    idx_minus = (k - 1,) + idx[1:]
    val_center = S[idx]
    val_plus = S[idx_plus]
    val_minus = S[idx_minus]
    a = val_plus + val_minus - 2.0 * val_center
    b = 0.5 * (val_plus - val_minus)
    valid = np.abs(b) < np.abs(a)
    shift_peak = np.zeros_like(b)
    np.divide(-b, a, out=shift_peak, where=valid)
    dskew_peak = 0.5 * b * shift_peak
    pitches = np.zeros_like(S)
    mags = np.zeros_like(S)
    pitches[idx] = (k + shift_peak) * float(sr) / n_fft
    mags[idx] = val_center + dskew_peak
    return pitches, mags


def _pitch_tuning(frequencies: Any, *, resolution: float = 0.01, bins_per_octave: int = 12) -> float:
    residual = np.mod(bins_per_octave * _hz_to_octs(frequencies), 1.0)
    residual[residual >= 0.5] -= 1.0
    bins = np.linspace(-0.5, 0.5, int(np.ceil(1.0 / resolution)) + 1)
    counts, tuning = np.histogram(residual, bins)
    return float(tuning[np.argmax(counts)])


def _estimate_tuning(y: np.ndarray, *, sr: int, bins_per_octave: int) -> float:
    """librosa.core.pitch.estimate_tuning(y=y, sr=sr, bins_per_octave=...)."""
    pitch, mag = _piptrack(y, sr=sr)
    pitch_mask = pitch > 0
    threshold = float(np.median(mag[pitch_mask])) if pitch_mask.any() else 0.0
    return _pitch_tuning(pitch[(mag >= threshold) & pitch_mask], resolution=0.01, bins_per_octave=bins_per_octave)


def _resample(y: np.ndarray, *, orig_sr: int, target_sr: int) -> np.ndarray:
    """librosa.resample(y, orig_sr, target_sr, res_type="soxr_hq", scale=True) for integer ratios."""
    ratio = float(target_sr) / orig_sr
    n_samples = int(np.ceil(y.shape[-1] * ratio))
    y_hat = soxr.resample(y, in_rate=orig_sr, out_rate=target_sr, quality="HQ")
    if len(y_hat) > n_samples:
        y_hat = y_hat[:n_samples]
    elif len(y_hat) < n_samples:
        y_hat = np.pad(y_hat, (0, n_samples - len(y_hat)))
    y_hat /= np.sqrt(ratio)
    return np.asarray(y_hat, dtype=y.dtype)


def _relative_bandwidth(freqs: np.ndarray) -> np.ndarray:
    bpo = np.empty_like(freqs)
    logf = np.log2(freqs)
    bpo[0] = 1 / (logf[1] - logf[0])
    bpo[-1] = 1 / (logf[-1] - logf[-2])
    bpo[1:-1] = 2 / (logf[2:] - logf[:-2])
    return (2.0 ** (2 / bpo) - 1) / (2.0 ** (2 / bpo) + 1)


def _wavelet_lengths(freqs: np.ndarray, *, sr: float, alpha: np.ndarray) -> tuple[np.ndarray, float]:
    """librosa.filters.wavelet_lengths(..., window="hann", filter_scale=1, gamma=0, alpha=alpha)."""
    q = float(1) / alpha
    f_cutoff = np.max(freqs * (1 + 0.5 * _HANN_BANDWIDTH / q) + 0.5 * 0)
    lengths = q * sr / (freqs + 0 / alpha)
    return lengths, float(f_cutoff)


def _wavelet_basis(freqs: np.ndarray, lengths: np.ndarray, *, sr: float) -> np.ndarray:
    """librosa.filters.wavelet(freqs, sr, filter_scale=1, window="hann", pad_fft=True, norm=1,
    gamma=0, alpha) -> complex64 filters (len(freqs), n_fft), n_fft a power of two."""
    filters = []
    for ilen, freq in zip(lengths, freqs):
        angles = np.arange(-ilen // 2, ilen // 2, dtype=float) * 2 * np.pi * freq / sr
        sig = (np.cos(angles) + 1j * np.sin(angles)).astype(np.complex64)
        sig *= scipy.signal.get_window("hann", len(sig), fftbins=True)
        sig /= np.sum(np.abs(sig).astype(float))
        filters.append(sig)
    max_len = int(2.0 ** np.ceil(np.log2(max(lengths))))
    basis = np.zeros((len(filters), max_len), dtype=np.complex64)
    for i, filt in enumerate(filters):
        lpad = int((max_len - len(filt)) // 2)
        basis[i, lpad : lpad + len(filt)] = filt
    return basis


def _sparsify_rows(x: np.ndarray, *, quantile: float = 0.01) -> csr_array:
    """librosa.util.sparsify_rows(x, quantile=0.01, dtype=complex64)."""
    mags = np.abs(x)
    norms = np.sum(mags, axis=1, keepdims=True)
    mag_sort = np.sort(mags, axis=1)
    cumulative_mag = np.cumsum(mag_sort / norms, axis=1)
    threshold_idx = np.argmin(cumulative_mag < quantile, axis=1)
    thresh = mag_sort[np.arange(x.shape[0]), threshold_idx]
    mask = mags >= thresh[:, np.newaxis]
    return csr_array((x * mask).astype(np.complex64))


def _num_two_factors(x: int) -> int:
    if x <= 0:
        return 0
    num_twos = 0
    while x % 2 == 0:
        num_twos += 1
        x //= 2
    return num_twos


def _cqt_response(y: np.ndarray, n_fft: int, hop_length: int, fft_basis: sparray) -> np.ndarray:
    """librosa.core.constantq.__cqt_response: STFT with a boxcar window, then the sparse basis."""
    D = stft(y, n_fft=n_fft, hop_length=hop_length, window="ones")
    return np.asarray(fft_basis.dot(D))


def _trim_stack(responses: list[np.ndarray], n_bins: int) -> np.ndarray:
    """librosa.core.constantq.__trim_stack."""
    max_col = min(c.shape[-1] for c in responses)
    out = np.empty((n_bins, max_col), dtype=np.complex64, order="F")
    end = n_bins
    for c in responses:
        n_oct = c.shape[0]
        if end < n_oct:
            out[:end, :] = c[-end:, :max_col]
        else:
            out[end - n_oct : end, :] = c[:, :max_col]
        end -= n_oct
    return out


def _cq_to_chroma(n_input: int, *, bins_per_octave: int, n_chroma: int = 12, fmin: float) -> np.ndarray:
    """librosa.filters.cq_to_chroma(n_input, bins_per_octave, n_chroma, fmin, window=None)."""
    n_merge = float(bins_per_octave) / n_chroma
    cq_to_ch = np.repeat(np.eye(n_chroma), int(n_merge), axis=1)
    cq_to_ch = np.roll(cq_to_ch, -int(n_merge // 2), axis=1)
    n_octaves = int(np.ceil(float(n_input) / bins_per_octave))
    cq_to_ch = np.tile(cq_to_ch, n_octaves)[:, :n_input]
    midi_0 = np.mod(_hz_to_midi(fmin), 12)
    roll = int(np.round(midi_0 * (n_chroma / 12.0)))
    return np.roll(cq_to_ch, roll, axis=0).astype(np.float32)


def chroma_cqt(y: np.ndarray, *, sr: int = 22050, hop_length: int = 512, n_octaves: int = 7, bins_per_octave: int = 36) -> np.ndarray:
    """librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop_length) -> (12, n_frames) float32.

    Follows librosa.core.constantq.vqt(intervals="equal", gamma=0, tuning=<estimated>,
    filter_scale=1, norm=1, sparsity=0.01, window="hann", scale=True, res_type="soxr_hq")."""
    tuning = _estimate_tuning(y, sr=sr, bins_per_octave=bins_per_octave)
    c1 = _note_to_hz(24)
    fmin = c1 * 2.0 ** (tuning / bins_per_octave)
    n_bins = n_octaves * bins_per_octave
    ratios = 2.0 ** (np.arange(0, bins_per_octave, dtype=float) / bins_per_octave)
    all_ratios = np.multiply.outer(
        2.0 ** np.arange(int(np.ceil(n_bins / bins_per_octave)), dtype=float), ratios
    ).flatten()[:n_bins]
    freqs = np.sort(all_ratios) * fmin
    alpha = _relative_bandwidth(freqs)
    lengths, filter_cutoff = _wavelet_lengths(freqs, sr=float(sr), alpha=alpha)
    nyquist = sr / 2.0
    if filter_cutoff > nyquist:
        raise ValueError(f"Filter cutoff frequency {filter_cutoff} exceeds Nyquist frequency {nyquist}.")
    # librosa.core.constantq.__early_downsample
    downsample_count = min(
        max(0, int(np.ceil(np.log2(nyquist / filter_cutoff))) - 1 - 1),
        max(0, _num_two_factors(hop_length) - n_octaves + 1),
    )
    if downsample_count > 0:
        factor = 2**downsample_count
        hop_length //= factor
        y = _resample(y, orig_sr=factor, target_sr=1)
        sr = sr / float(factor)
    n_filters = min(bins_per_octave, n_bins)
    my_y, my_sr, my_hop = y, float(sr), hop_length
    responses = []
    for i in range(n_octaves):
        sl = slice(-n_filters, None) if i == 0 else slice(-n_filters * (i + 1), -n_filters * i)
        freqs_oct = freqs[sl]
        alpha_oct = alpha[sl]
        lengths_oct, _ = _wavelet_lengths(freqs_oct, sr=my_sr, alpha=alpha_oct)
        basis = _wavelet_basis(freqs_oct, lengths_oct, sr=my_sr)
        n_fft = basis.shape[1]
        basis = (basis * (lengths_oct[:, np.newaxis] / float(n_fft))).astype(np.complex64)
        fft_basis = scipy.fft.fft(basis, n=n_fft, axis=1)[:, : n_fft // 2 + 1]
        fft_basis = _sparsify_rows(fft_basis, quantile=0.01)
        fft_basis = fft_basis * np.sqrt(sr / my_sr)
        responses.append(_cqt_response(my_y, n_fft, my_hop, fft_basis))
        if i < n_octaves - 1:
            f_max_next = freqs[sl.start - 1]
            if my_hop % 2 == 0 and f_max_next <= my_sr / 5:
                my_hop //= 2
                my_sr /= 2.0
                my_y = _resample(my_y, orig_sr=2, target_sr=1)
    C = _trim_stack(responses, n_bins)
    C /= np.sqrt(lengths[:, np.newaxis])
    return _chroma_from_cqt(np.abs(C), fmin=c1, bins_per_octave=bins_per_octave)


def _chroma_from_cqt(C: np.ndarray, *, fmin: float, bins_per_octave: int, n_chroma: int = 12) -> np.ndarray:
    """chroma_cqt: cq_to_chroma projection, threshold 0, then util.normalize(norm=inf, axis=-2)."""
    cq_to_chr = _cq_to_chroma(C.shape[0], bins_per_octave=bins_per_octave, n_chroma=n_chroma, fmin=fmin)
    chroma = np.einsum("cf,...ft->...ct", cq_to_chr, C, optimize=True)
    chroma[chroma < 0.0] = 0.0
    mag = np.abs(chroma).astype(float)
    length = np.max(mag, axis=-2, keepdims=True)
    small = length < _TINY64
    length[small] = 1.0
    out = np.empty_like(chroma)
    out[:] = chroma / length
    return out
