"""Four-state VCD observation and hardware event analysis."""
from runtime.waveform.vcd_reader import read_vcd
from runtime.waveform.waveform_index import WaveformIndex

__all__ = ["read_vcd", "WaveformIndex"]
