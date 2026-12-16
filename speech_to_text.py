# -*- coding: utf-8 -*-
"""Yerel (çevrimdışı) konuşma → metin katmanı: `faster-whisper` sarmalayıcısı.

Sesli notlar cihazdan ÇIKMAZ: model ilk kullanımda bir kere indirilir
(varsayılan `APP_DIR/models`), sonrasında tamamen çevrimdışı çalışır. Telegram
sesli mesajları Opus/.oga biçimindedir; çözme işini faster-whisper'ın
beraberinde gelen PyAV yaptığı için ayrıca ffmpeg kurmak GEREKMEZ.

`faster-whisper` kurulu değilse bu modül yine sorunsuz import edilir:
`available()` False döner, çağıran taraf kullanıcıya net bir mesaj gösterir.
Model örneği süreç içinde önbelleğe alınır (her notta yeniden yüklenmez).
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, Optional

DEFAULT_MODEL = 'small'
SUPPORTED_MODELS = ('tiny', 'base', 'small', 'medium', 'large-v3')
DEFAULT_LANGUAGE = 'tr'
MODELS_DIRNAME = 'models'

_models: Dict[str, Any] = {}
_model_lock = threading.Lock()

LoggerFn = Callable[[str], None]


class SpeechToTextError(Exception):
    """Ses dosyası çözülemedi / model yüklenemedi."""


def available() -> bool:
    """faster-whisper kurulu mu? (import denemesi ~ms)"""
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def installed_version() -> str:
    try:
        import faster_whisper
        return str(getattr(faster_whisper, '__version__', '') or '')
    except Exception:
        return ''


def models_root(app_dir: str = '', override: str = '') -> str:
    """Model klasörü: ayarda klasör verilmişse o, yoksa `<app_dir>/models`."""
    if override:
        return os.path.abspath(override)
    return os.path.join(app_dir or os.getcwd(), MODELS_DIRNAME)


def normalize_model(model_size: Any) -> str:
    name = str(model_size or '').strip() or DEFAULT_MODEL
    return name


def status(app_dir: str = '', download_root: str = '') -> Dict[str, Any]:
    """UI / bot için kurulum durumu (ağ isteği yapmaz)."""
    ok = available()
    return {
        'available': ok,
        'version': installed_version(),
        'models_root': models_root(app_dir, download_root),
        'loaded_models': sorted(_models.keys()),
        'supported_models': list(SUPPORTED_MODELS),
        'default_model': DEFAULT_MODEL,
        'hint': '' if ok else 'faster-whisper kurulu değil: python -m pip install faster-whisper',
    }


def unload(model_size: Optional[str] = None) -> None:
    """Bellekteki model(ler)i boşaltır (testler/bellek tasarrufu)."""
    with _model_lock:
        if model_size is None:
            _models.clear()
        else:
            for key in [k for k in _models if k.split('@', 1)[0] == normalize_model(model_size)]:
                _models.pop(key, None)


def get_model(model_size: Any = DEFAULT_MODEL, download_root: str = '',
              device: str = 'cpu', compute_type: str = 'int8',
              logger: Optional[LoggerFn] = None) -> Any:
    """Modeli (thread-safe) önbellekten döndürür; yoksa indirir/yükler."""
    name = normalize_model(model_size)
    root = os.path.abspath(download_root) if download_root else ''
    key = f"{name}@{root or 'default'}#{compute_type}"
    with _model_lock:
        cached = _models.get(key)
        if cached is not None:
            return cached
        if not available():
            raise SpeechToTextError(
                'faster-whisper kurulu değil (python -m pip install faster-whisper).')
        from faster_whisper import WhisperModel

        if root:
            os.makedirs(root, exist_ok=True)
        attempts = [compute_type] if compute_type else ['int8']
        if 'int8' not in attempts:
            attempts.append('int8')
        attempts.extend(['int8_float32', 'float32'])
        last_error = None
        for ct in dict.fromkeys(attempts):
            try:
                if logger:
                    logger(f"Whisper modeli yükleniyor: {name} ({ct})")
                kwargs: Dict[str, Any] = {'device': device, 'compute_type': ct}
                if root:
                    kwargs['download_root'] = root
                model = WhisperModel(name, **kwargs)
            except Exception as e:                       # indirme/yükleme hatası
                last_error = e
                continue
            _models[key] = model
            return model
        raise SpeechToTextError(f"Model yüklenemedi ({name}): {last_error}")


def transcribe(audio_path: str, model_size: Any = DEFAULT_MODEL, download_root: str = '',
               language: str = DEFAULT_LANGUAGE, beam_size: int = 1,
               vad_filter: bool = True, logger: Optional[LoggerFn] = None) -> Dict[str, Any]:
    """Ses dosyasını metne çevirir. Sonuç: {'text', 'language', 'duration', …}."""
    if not audio_path or not os.path.isfile(audio_path):
        raise SpeechToTextError(f"Ses dosyası bulunamadı: {audio_path}")
    if os.path.getsize(audio_path) <= 0:
        raise SpeechToTextError('Ses dosyası boş.')
    model = get_model(model_size, download_root=download_root, logger=logger)
    t0 = time.time()
    try:
        segments, info = model.transcribe(
            audio_path,
            language=(str(language).strip() or None),
            beam_size=max(1, int(beam_size or 1)),
            vad_filter=bool(vad_filter),
            condition_on_previous_text=False,
            word_timestamps=False,
        )
        parts = [str(getattr(seg, 'text', '') or '').strip() for seg in segments]
    except Exception as e:
        raise SpeechToTextError(f"Ses çözümlenemedi: {e}")
    text = ' '.join(p for p in parts if p).strip()
    return {
        'text': text,
        'language': str(getattr(info, 'language', '') or ''),
        'language_probability': float(getattr(info, 'language_probability', 0.0) or 0.0),
        'duration': float(getattr(info, 'duration', 0.0) or 0.0),
        'segments': len([p for p in parts if p]),
        'model': normalize_model(model_size),
        'elapsed': round(time.time() - t0, 2),
    }
