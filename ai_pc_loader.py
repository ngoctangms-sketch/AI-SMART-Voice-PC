import hashlib
import importlib.util
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def expected_source_hashes():
    from ai_pc_integrity import expected_source_hashes as local_hashes
    return local_hashes(ROOT)


def load_restored():
    for name,expected in expected_source_hashes().items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=expected:
            raise RuntimeError('Verified AI PC source hash changed: '+name)
    spec=importlib.util.spec_from_file_location('meomeo_g44_restored',ROOT/'smart_voice_tv.py')
    assistant=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(assistant)
    # Original G4.4 stores learned aliases in USERPROFILE. Use the preserved copy
    # without changing USERPROFILE (needed for real Windows desktop shortcuts).
    assistant.MEMORY_FILE=str(ROOT/'meomeo_memory.json')
    assistant.SMART_MEMORY=assistant.load_memory()
    # The original voice-restart command launches __file__; keep that command
    # inside this restoration launcher so future alias writes stay isolated too.
    assistant.__file__=str(Path(__file__).resolve())
    return assistant


