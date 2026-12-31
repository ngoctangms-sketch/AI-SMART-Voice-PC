"""Local release integrity check, independent of historical backup paths.

SHA256 detects accidental modification; this is not a digital signature or an
OS security boundary against somebody who can edit both source and manifest.
"""
import hashlib
import json
from pathlib import Path
import re
from ai_pc_product import PRODUCT_NAME,VERSION

RUNTIME_FILES = ('Start-AI-PC.ps1', 'ai_pc_center.py', 'ai_pc_desktop.py', 'ai_pc_devices.py', 'ai_pc_health.py', 'ai_pc_instance.py', 'ai_pc_integrity.py', 'ai_pc_local_files.py', 'ai_pc_organizer.py', 'ai_pc_presence.py', 'ai_pc_product.py', 'ai_pc_productivity.py', 'ai_pc_productivity_ui.py', 'ai_pc_recovery.py', 'ai_pc_session.py', 'ai_pc_settings.py', 'ai_pc_settings_ui.py', 'ai_pc_startup.py', 'ai_pc_theme.py', 'ai_pc_tray.py', 'run_ai_pc.py', 'ai_pc_loader.py', 'run_ai_pc.py', 'smart_tv_app_discovery.py', 'smart_tv_app_host.ps1', 'smart_tv_app_native.cs', 'smart_tv_app_registry.py', 'smart_tv_apps.py', 'smart_tv_audio.py', 'smart_tv_chat.py', 'smart_tv_chat_backend.py', 'smart_tv_chat_choice.py', 'smart_tv_chat_host.ps1', 'smart_tv_chat_native.cs', 'smart_tv_chat_provider.py', 'smart_tv_context.py', 'smart_tv_control_host.ps1', 'smart_tv_control_native.cs', 'smart_tv_controls.py', 'smart_tv_conversation.py', 'smart_tv_diagnostics.py', 'smart_tv_info.py', 'smart_tv_input.py', 'smart_tv_kids.py', 'smart_tv_kids_content.py', 'smart_tv_kids_runtime.py', 'smart_tv_math.py', 'smart_tv_math_trace.py', 'smart_tv_natural_audio.py', 'smart_tv_parent.py', 'smart_tv_routing_diagnostic.py', 'smart_tv_routing_trace.py', 'smart_tv_safety.py', 'smart_tv_speech_text.py', 'smart_tv_voice.py', 'smart_tv_voice_player.ps1', 'smart_tv_voice_profiles.py', 'smart_tv_web.py', 'smart_voice_tv.py')


class IntegrityError(RuntimeError):
    pass


def expected_source_hashes(root):
    root = Path(root).resolve()
    try:
        path = root/'AI_PC_SOURCE_MANIFEST.json'
        if path.stat().st_size > 131072:
            raise ValueError('oversized manifest')
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(manifest, dict) or manifest.get('schema') != 1 or manifest.get('product') != PRODUCT_NAME or manifest.get('version') != VERSION:
            raise ValueError('invalid manifest')
        hashes = manifest['runtime_sha256']
        if not isinstance(hashes, dict) or set(hashes) != set(RUNTIME_FILES):
            raise ValueError('incomplete runtime inventory')
        for name, digest in hashes.items():
            if not re.fullmatch(r'[A-Za-z0-9_-]+\.(?:py|ps1|cs)', name):
                raise ValueError('invalid runtime filename')
            if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
                raise ValueError('invalid digest')
            if (root/name).resolve().parent != root:
                raise ValueError('runtime points outside project')
        return hashes
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        raise IntegrityError('Manifest AI PC thiếu hoặc không hợp lệ; chưa khởi động.') from None


def verify_runtime(root):
    root = Path(root).resolve()
    hashes = expected_source_hashes(root)
    for name, expected in hashes.items():
        try:
            actual = hashlib.sha256((root/name).read_bytes()).hexdigest()
        except OSError:
            raise IntegrityError('Thiếu file AI PC: '+name) from None
        if actual != expected:
            raise IntegrityError('File AI PC đã thay đổi: '+name)
    return hashes
