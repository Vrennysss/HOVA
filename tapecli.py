# -*- coding: utf-8 -*-
"""Точка входа для сборки exe: pyinstaller tapecli.py

Без аргументов запускает GUI (как команда serve), с аргументами работает как CLI.
"""
import sys

from tapebk.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["serve", "--hide-console"]))
