# -*- coding: utf-8 -*-
"""Uygulama klasörü (EXE ve kaynak çalıştırma için)."""

import os
import sys


# When frozen as EXE, __file__ points to _MEIPASS temp dir.
# We need the directory where the EXE itself lives.
if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
