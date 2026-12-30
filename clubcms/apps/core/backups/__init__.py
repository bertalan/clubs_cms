"""
Copies of the whole site: how they are made, sent, checked and restored.

Read docs/backups.md first. From the bottom up: ``sealed`` encrypts a file,
``destinations`` keep files, ``store`` knows where each part of a copy is, ``engine`` makes
and checks a copy, ``restore`` brings one back, ``jobs`` runs them in the worker.
"""
