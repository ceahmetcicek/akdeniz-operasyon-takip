# -*- coding: utf-8 -*-
"""Yerel ses → metin (Whisper) kurulum kontrolü / ölçüm aracı.

Kullanım:
    python check_stt.py                     # testdata/voice_sample.oga + model 'small'
    python check_stt.py kayit.oga           # kendi ses dosyan
    python check_stt.py kayit.oga medium    # başka model (tiny…large-v3)
    python check_stt.py kayit.oga small tr  # dil seçimi (varsayılan tr)

Sesli not Telegram'dan `.oga` (OGG/Opus) olarak gelir; çözme işini
faster-whisper ile birlikte kurulan PyAV yaptığı için **ffmpeg gerekmez**.
"""
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import speech_to_text as stt


def main(argv):
    sample = argv[1] if len(argv) > 1 else os.path.join('testdata', 'voice_sample.oga')
    model = argv[2] if len(argv) > 2 else stt.DEFAULT_MODEL
    language = argv[3] if len(argv) > 3 else stt.DEFAULT_LANGUAGE

    info = stt.status(os.getcwd())
    print("Kurulum :", "HAZIR" if info['available'] else "YOK",
          f"(faster-whisper {info['version'] or '—'})")
    print("Model   :", model, "· dil:", language)
    print("Klasör  :", info['models_root'])
    if not info['available']:
        print("\nKurulum için:  python -m pip install faster-whisper")
        return 1
    if not os.path.isfile(sample):
        print(f"\nSes dosyası bulunamadı: {sample}")
        print("Kullanım: python check_stt.py [ses_dosyası] [model] [dil]")
        return 1

    t0 = time.time()
    try:
        res = stt.transcribe(sample, model_size=model, download_root=info['models_root'],
                             language=language)
    except stt.SpeechToTextError as e:
        print(f"\nHATA: {e}")
        return 1
    total = time.time() - t0
    print(f"\nSes      : {sample} ({res['duration']:.1f} sn)")
    print(f"Süre     : {total:.1f} sn (ilk çağrı model yüklemesini de içerir)")
    print(f"Algılanan dil: {res['language']} (olasılık {res['language_probability']:.2f})")
    print(f"Metin    : {res['text']!r}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
