"""AI PC — đo độ chính xác ra lệnh bằng giọng nói (G4.9.6).

Hai chế độ:
  --text  Kiểm tra bộ câu thử bằng văn bản: không mic, không mạng. Xác nhận
          bộ phân tích lệnh hiểu đúng từng câu khi nghe hoàn hảo.
  (mặc định) Đọc từng câu qua microphone thật, gửi Google STT như AI PC rồi
          chấm điểm: wake word (logic G4.9.5 cũ và G4.9.6 mới trên cùng đoạn
          âm), lệnh được hiểu, độ tin cậy, độ trễ.

Không bao giờ thực thi lệnh (không mở web/ứng dụng, không bấm phím, không
phát loa). Không lưu âm thanh. Báo cáo chỉ chứa câu thử anh đọc và chữ
Google nghe được, lưu trong thư mục voice_bench_results.
"""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
PHRASES = ROOT/'ai_pc_voice_bench_phrases.json'
RESULTS = ROOT/'voice_bench_results'
BLOCK_SECONDS = .1
MIN_SPEECH_SECONDS = .3          # giống smart_voice_tv._MIN_SPEECH_SECONDS
APP_CONFIRM_BELOW = .6           # giống smart_voice_tv._APP_CONFIRM_BELOW
OPEN_REQUEST = re.compile(r'^(?:(?:hay|lam on)\s+)?(?:mo|bat|khoi dong|khoi chay)\s+\S')


# ---------------------------------------------------------------- bộ câu thử
def load_phrases(path=PHRASES):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('phrases'), list):
        raise ValueError('File câu thử phải có schema 1 và danh sách phrases')
    rows = []
    for index, row in enumerate(data['phrases'], start=1):
        if (not isinstance(row, dict) or not isinstance(row.get('cau'), str) or not row['cau'].strip()
                or not isinstance(row.get('mong_doi'), str) or len(row['cau']) > 200):
            raise ValueError(f'Câu thử số {index} thiếu "cau" hoặc "mong_doi"')
        rows.append({'id': str(row.get('id') or index), 'nhom': str(row.get('nhom') or 'Khác'),
                     'cau': row['cau'].strip(), 'mong_doi': row['mong_doi'].strip()})
    if not rows:
        raise ValueError('Chưa có câu thử nào')
    return rows


# ---------------------------------------------------------- logic nhận lệnh
class Router:
    """Chỉ dùng các bộ phân tích thật của AI PC; không gọi hàm thực thi nào."""
    def __init__(self):
        from smart_tv_app_registry import AliasStore, parse_app_request, key
        from smart_tv_controls import parse_control_command
        from smart_tv_web import parse_web_command
        from smart_tv_math import is_math_intent
        from smart_tv_kids import entry_intent
        from smart_tv_info import InfoEngine, load_config, normalize
        from ai_pc_productivity import intent as productivity_intent
        from smart_tv_voice import inspect_wake, _wake_fold
        self.parse_app_request, self.key = parse_app_request, key
        self.parse_control_command, self.parse_web_command = parse_control_command, parse_web_command
        self.is_math_intent, self.kids_entry, self.normalize = is_math_intent, entry_intent, normalize
        self.productivity_intent, self.inspect_wake, self.fold = productivity_intent, inspect_wake, _wake_fold
        self.vocabulary = AliasStore(ROOT/'smart_tv_app_aliases.json').vocabulary()
        self._history = tempfile.TemporaryDirectory(prefix='ai_pc_bench_')
        self.info = InfoEngine(load_config(ROOT/'smart_voice_tv_config.json'), Path(self._history.name)/'gold.json')

    def known_app(self, command):
        request = self.parse_app_request(command, self.vocabulary)
        return request is not None and request.action in ('launch', 'focus') and bool(request.target)

    def route(self, command):
        if command is None:
            return 'none'
        if not command.strip():
            return 'wake_only'
        if self.kids_entry(command):
            return 'kids'
        productivity = self.productivity_intent(command)
        if productivity:
            return 'productivity:'+productivity.lower()
        if self.is_math_intent(command):
            return 'math'
        app = self.parse_app_request(command, self.vocabulary)
        if app is not None and app.target:
            return 'app:'+app.target
        control = self.parse_control_command(command)
        if control is not None:
            return 'control:'+control.action
        web = self.parse_web_command(command)
        if web is not None:
            return 'web:'+web.mode
        topic = self.info.classify(self.normalize(command))
        if topic:
            return 'info:'+topic
        return 'conversation'

    def old_wake_command(self, transcript):
        """Logic G4.9.5: chỉ cách nghe đầu tiên, chỉ "meo meo"/"này meo meo"."""
        gap = r'[\s,;:.!?-]+'
        folded = self.fold(transcript)
        return bool(re.match(r'^(?:nay'+gap+r')?(?:meo'+gap+r'meo|meomeo)(?!\w)', folded))

    def evaluate(self, recognition):
        """Kết quả theo G4.9.6 cho một Recognition đã chọn cách nghe."""
        decision = self.inspect_wake(recognition.text)
        command, from_alternative = decision.command, False
        if decision.matched and command and OPEN_REQUEST.match(self.key(command)) and not self.known_app(command):
            for position, alternative in enumerate(recognition.alternatives):
                if position == recognition.alternative_index:
                    continue
                candidate = self.inspect_wake(alternative).command
                if candidate and self.known_app(candidate):
                    command, from_alternative = candidate, True
                    break
        route = self.route(command if decision.matched else None)
        asks = route.startswith('app:') and (from_alternative or (
            recognition.confidence is not None and recognition.confidence < APP_CONFIRM_BELOW))
        return {'wake': decision.matched, 'command': command, 'route': route,
                'app_from_alternative': from_alternative, 'would_ask_confirmation': asks}

    def close(self):
        self._history.cleanup()


def route_matches(expected, actual):
    return actual == expected or (expected.endswith(':*') and actual.startswith(expected[:-1]))


# --------------------------------------------------------------- chế độ text
def text_mode(phrases):
    from smart_tv_voice import google_recognition
    router = Router()
    failures = 0
    try:
        for row in phrases:
            result = router.evaluate(google_recognition({'alternative': [{'transcript': row['cau'], 'confidence': .99}]}))
            ok = route_matches(row['mong_doi'], result['route'])
            failures += not ok
            print(f"{'ĐẠT ' if ok else 'SAI '} [{row['nhom']}] {row['cau']!r} → {result['route']}"
                  + ('' if ok else f"  (mong đợi {row['mong_doi']})"))
    finally:
        router.close()
    print(f'\n{len(phrases)-failures}/{len(phrases)} câu được hiểu đúng khi nghe hoàn hảo (văn bản, không mic).')
    return 0 if not failures else 1


# ---------------------------------------------------------------- microphone
def microphone_index(sd):
    config = json.loads((ROOT/'smart_voice_tv_config.json').read_text(encoding='utf-8-sig'))
    identity = config.get('microphone_device')
    if identity:
        from ai_pc_settings import input_devices
        for index, candidate in input_devices(sd):
            if candidate == identity:
                return index
        raise OSError('Không thấy microphone đã chọn trong cài đặt AI PC')
    return None  # thiết bị mặc định của Windows


def rms_levels(np, data):
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(samples*samples))) if len(samples) else 0.


def calibrate(sd, np, device, rate):
    audio = sd.rec(int(rate*1.5), samplerate=rate, channels=1, dtype='int16', device=device)
    sd.wait()
    values = np.asarray(audio, dtype=np.float32).reshape(-1)
    block = int(rate*BLOCK_SECONDS)
    levels = [float(np.sqrt(np.mean(chunk*chunk))) for chunk in np.array_split(values, max(1, len(values)//block))]
    return float(min(12000, max(450, np.percentile(levels, 75)+350)))


def record_utterance(sd, np, device, rate, threshold, silence_seconds, *, wait_seconds=10, max_seconds=15):
    """Thu như AI PC: 500ms trước khi vượt ngưỡng, dừng sau khoảng lặng."""
    import queue
    chunks = queue.Queue()
    def callback(indata, frames, time_info, status):
        chunks.put(bytes(indata))
    audio, pre_roll = bytearray(), []
    voiced = longest = run = 0
    recording, started, last_voice = False, None, None
    opened, now = 0., 0.
    with sd.RawInputStream(samplerate=rate, blocksize=int(rate*BLOCK_SECONDS), device=device,
                           dtype='int16', channels=1, callback=callback):
        while True:
            try:
                chunk = chunks.get(timeout=1)
            except queue.Empty:
                raise OSError('Microphone không gửi dữ liệu')
            now += BLOCK_SECONDS  # thời gian theo âm thanh đã nhận, không theo đồng hồ
            if rms_levels(np, chunk) > threshold:
                voiced += 1; run += 1; longest = max(longest, run); last_voice = now
                if not recording:
                    recording, started = True, now
                    audio.extend(b''.join(pre_roll)); pre_roll.clear()
                audio.extend(chunk)
            elif recording:
                run = 0; audio.extend(chunk)
                if now-last_voice >= silence_seconds:
                    break
            else:
                pre_roll = (pre_roll+[chunk])[-5:]
                if now-opened > wait_seconds:
                    return None
            if recording and now-started >= max_seconds:
                break
    return {'pcm': bytes(audio), 'voiced_seconds': round(voiced*BLOCK_SECONDS, 2),
            'sustained': longest >= 3, 'seconds': round(len(audio)/2/rate, 2)}


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered)-1, max(0, math.ceil(fraction*len(ordered))-1))] if ordered else None


def summarize(rows):
    expects_wake = [r for r in rows if r['mong_doi'] != 'none']
    rejects = [r for r in rows if r['mong_doi'] == 'none']
    heard = [r for r in rows if r.get('stt') == 'OK']
    stt_ms = [r['stt_ms'] for r in rows if r.get('stt_ms') is not None]
    confidence = [r['confidence'] for r in heard if r.get('confidence') is not None]
    rate = lambda part, whole: None if not whole else round(100*part/whole, 1)
    return {
        'so_lan_doc': len(rows),
        'google_nghe_duoc_pct': rate(len(heard), len(rows)),
        'chu_khop_hoan_toan_pct': rate(sum(r.get('exact_text', False) for r in rows), len(rows)),
        'wake_dung_G495_pct': rate(sum(r.get('old_wake', False) for r in expects_wake), len(expects_wake)),
        'wake_dung_G496_pct': rate(sum(r.get('wake', False) for r in expects_wake), len(expects_wake)),
        'wake_nham_cau_khong_goi': sum(r.get('wake', False) for r in rejects),
        'lenh_hieu_dung_pct': rate(sum(r.get('route_ok', False) for r in rows), len(rows)),
        'se_hoi_lai': sum(r.get('would_ask_confirmation', False) for r in rows),
        'cuu_nho_phuong_an_khac': sum(r.get('alternative_index', 0) > 0 or r.get('app_from_alternative', False) for r in rows),
        'bi_loc_tieng_dong_ngan': sum(r.get('dropped_as_short', False) for r in rows),
        'stt_ms_trung_binh': round(sum(stt_ms)/len(stt_ms)) if stt_ms else None,
        'stt_ms_p90': percentile(stt_ms, .9),
        'do_tin_cay_trung_binh': round(sum(confidence)/len(confidence), 3) if confidence else None,
        'do_tin_cay_thap_nhat': min(confidence) if confidence else None,
    }


def markdown(report):
    s = report['tong_hop']
    pct = lambda v: '—' if v is None else f'{v}%'
    lines = [f"# AI PC {report['version']}: đo giọng nói {report['thoi_gian']}", '',
             f"Microphone: {report['microphone']} · ngưỡng VAD {report['vad']:.0f} · {s['so_lan_doc']} lần đọc", '',
             '| Chỉ số | Kết quả |', '|---|---|',
             f"| Google nghe ra chữ | {pct(s['google_nghe_duoc_pct'])} |",
             f"| Chữ khớp hoàn toàn câu thử | {pct(s['chu_khop_hoan_toan_pct'])} |",
             f"| Wake word nhận đúng: logic cũ G4.9.5 | {pct(s['wake_dung_G495_pct'])} |",
             f"| Wake word nhận đúng: logic mới G4.9.6 | {pct(s['wake_dung_G496_pct'])} |",
             f"| Gọi nhầm ở câu không gọi meo meo | {s['wake_nham_cau_khong_goi']} |",
             f"| Lệnh được hiểu đúng | {pct(s['lenh_hieu_dung_pct'])} |",
             f"| Sẽ hỏi lại trước khi mở | {s['se_hoi_lai']} |",
             f"| Được cứu nhờ cách nghe khác của Google | {s['cuu_nho_phuong_an_khac']} |",
             f"| Bị bỏ vì quá ngắn (<300ms tiếng nói) | {s['bi_loc_tieng_dong_ngan']} |",
             f"| Thời gian Google nhận dạng (trung bình / p90) | {s['stt_ms_trung_binh']} / {s['stt_ms_p90']} ms |",
             f"| Độ tin cậy (trung bình / thấp nhất) | {s['do_tin_cay_trung_binh']} / {s['do_tin_cay_thap_nhat']} |",
             '', '## Các lần chưa đúng', '']
    misses = [r for r in report['ket_qua'] if not r.get('route_ok')]
    if not misses:
        lines.append('Không có.')
    else:
        lines += ['| Nhóm | Câu thử | Google nghe | Hiểu thành | Mong đợi |', '|---|---|---|---|---|']
        for r in misses:
            heard = (r.get('google') or [r.get('stt', '')])[0].replace('|', '/')
            lines.append(f"| {r['nhom']} | {r['cau']} | {heard} | {r.get('route', '—')} | {r['mong_doi']} |")
    return '\n'.join(lines)+'\n'


def microphone_mode(phrases, repeats, assistant_paused):
    from run_ai_pc import another_assistant_running
    if another_assistant_running() and not assistant_paused:
        print('AI PC đang chạy và sẽ nghe cùng lúc, có thể mở thật YouTube/ứng dụng khi anh đọc câu thử.\n'
              'Hãy nhấn "Tạm ngưng nghe" trên AI PC (hoặc Thoát AI PC), rồi chạy lại với --da-tam-dung.')
        return 2
    import numpy as np
    import sounddevice as sd
    import speech_recognition as sr
    from smart_tv_voice import google_recognition, text_key, _wake_fold
    config = json.loads((ROOT/'smart_voice_tv_config.json').read_text(encoding='utf-8-sig'))
    silence = float(config.get('vad_silence_seconds', .6))
    device = microphone_index(sd)
    info = sd.query_devices(device, 'input')
    rate = 16000
    try:
        sd.check_input_settings(device=device, channels=1, dtype='int16', samplerate=rate)
    except Exception:
        rate = int(info['default_samplerate'])
    print(f"Microphone: {info['name']}. Giữ yên lặng 1,5 giây để đo tiếng ồn nền…")
    threshold = calibrate(sd, np, device, rate)
    print(f'Ngưỡng VAD = {threshold:.0f}. Mỗi câu: nhấn Enter rồi đọc. s = bỏ qua, q = dừng.\n')
    recognizer = sr.Recognizer(); recognizer.operation_timeout = 8
    router = Router(); rows = []
    plan = [row for row in phrases for _ in range(repeats)]
    try:
        for number, row in enumerate(plan, start=1):
            answer = input(f"[{number}/{len(plan)}] {row['nhom']}: «{row['cau']}»  ").strip().lower()
            if answer == 'q':
                break
            if answer == 's':
                continue
            print('   … đang nghe')
            captured = record_utterance(sd, np, device, rate, threshold, silence)
            result = dict(row)
            if captured is None:
                result.update(stt='KHONG_NGHE_THAY', route='none', route_ok=row['mong_doi'] == 'none')
                print('   ✗ Không nghe thấy tiếng nói trong 10 giây.'); rows.append(result); continue
            result.update(voiced_seconds=captured['voiced_seconds'], audio_seconds=captured['seconds'],
                          dropped_as_short=captured['voiced_seconds'] < MIN_SPEECH_SECONDS)
            started = time.perf_counter()
            try:
                payload = recognizer.recognize_google(sr.AudioData(captured['pcm'], rate, 2), language='vi-VN', show_all=True)
            except sr.RequestError:
                payload = None; result['stt'] = 'LOI_MANG'
            result['stt_ms'] = round((time.perf_counter()-started)*1000)
            try:
                recognition = google_recognition(payload)
            except ValueError:
                result.setdefault('stt', 'KHONG_RA_CHU')
                result.update(route='none', route_ok=row['mong_doi'] == 'none')
                print(f"   ✗ Google không ra chữ ({result['stt']})."); rows.append(result); continue
            evaluation = router.evaluate(recognition)
            alternatives = list(recognition.alternatives)
            result.update(stt='OK', google=alternatives, chosen=recognition.raw_text,
                          alternative_index=recognition.alternative_index, confidence=recognition.confidence,
                          exact_text=re.sub(r'[^\w ]', '', _wake_fold(alternatives[0])) == re.sub(r'[^\w ]', '', _wake_fold(row['cau'])),
                          old_wake=router.old_wake_command(alternatives[0]), **evaluation)
            if result['dropped_as_short']:
                result['wake'] = False; result['route'] = 'none'
            result['route_ok'] = route_matches(row['mong_doi'], result['route'])
            mark = '✓' if result['route_ok'] else '✗'
            conf = '—' if recognition.confidence is None else f'{recognition.confidence:.2f}'
            extra = ' · hỏi lại' if result.get('would_ask_confirmation') else ''
            extra += f' · cách nghe thứ {recognition.alternative_index+1}' if recognition.alternative_index else ''
            print(f"   {mark} nghe: «{alternatives[0]}» → {result['route']} (tin cậy {conf}, {result['stt_ms']}ms{extra})")
            rows.append(result)
    except (KeyboardInterrupt, EOFError):
        print('\nDừng theo yêu cầu.')
    finally:
        router.close()
    if not rows:
        print('Chưa có lần đọc nào; không tạo báo cáo.'); return 1
    from ai_pc_product import VERSION
    stamp = datetime.now()
    report = {'schema': 1, 'version': VERSION, 'thoi_gian': stamp.strftime('%Y-%m-%d %H:%M'),
              'microphone': info['name'], 'vad': threshold, 'sample_rate': rate,
              'ghi_chu': 'Không lưu âm thanh. Không thực thi lệnh. STT dùng Google như AI PC.',
              'tong_hop': summarize(rows), 'ket_qua': rows}
    RESULTS.mkdir(exist_ok=True)
    base = RESULTS/('AI_PC_VOICE_BENCH_'+stamp.strftime('%Y%m%d_%H%M%S'))
    base.with_suffix('.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    base.with_suffix('.md').write_text(markdown(report), encoding='utf-8')
    print('\n'+markdown(report))
    print('Đã lưu: '+str(base.with_suffix('.md')))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='AI PC — đo độ chính xác ra lệnh bằng giọng nói')
    parser.add_argument('--text', action='store_true', help='Chỉ kiểm tra bộ câu thử bằng văn bản; không mic, không mạng')
    parser.add_argument('--cau', type=Path, default=PHRASES, help='File câu thử JSON (mặc định ai_pc_voice_bench_phrases.json)')
    parser.add_argument('--lan', type=int, default=1, choices=range(1, 6), metavar='1-5', help='Số lần đọc mỗi câu')
    parser.add_argument('--da-tam-dung', action='store_true', help='Anh đã nhấn "Tạm ngưng nghe" trên AI PC đang chạy')
    args = parser.parse_args(argv)
    try:
        phrases = load_phrases(args.cau)
    except (OSError, ValueError) as exc:
        print('[Câu thử]: '+str(exc)); return 3
    if args.text:
        return text_mode(phrases)
    try:
        return microphone_mode(phrases, args.lan, args.da_tam_dung)
    except OSError as exc:
        print('[Microphone]: '+str(exc)); return 4


if __name__ == '__main__':
    raise SystemExit(main())
