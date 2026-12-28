"""Stateless serverless compute package for the hosted web version of music-notation-extractor.

Imports ``sc_engine`` directly from ``engine/`` and runs the desktop's own pipeline and
score importer. Only the parts that need the desktop's heavy runtime are replaced:
note detection (ONNX instead of TensorFlow), timing (``librosa_port`` instead of
librosa's numba-JIT routines) and audio denoising (``transcribe_web``). Everything
else — FFmpeg decode, acoustic profile, music21 notation and import, Verovio and
ReportLab exports, MIDI writers — is the shared engine code.
"""
