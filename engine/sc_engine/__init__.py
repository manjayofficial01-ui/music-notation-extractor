"""ScoreScribe engine: audio-to-note-events-to-notation pipeline.

Phase 1 (detection) and Phase 2 (notation) are separate layers. The detected
performance timing (seconds) is never overwritten by the notated timing
(quarter lengths).
"""

__version__ = "0.10.0"
