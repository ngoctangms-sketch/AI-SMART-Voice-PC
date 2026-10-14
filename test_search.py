import html as html_lib
import os
import re
import subprocess
import urllib.parse
import urllib.request
import asyncio
import edge_tts

def get_live_answer(query):
    print(f"[1/3] Đang tìm kiếm thông tin cho: '{query}'...")
    # Bóc tách trực tiếp không cần API key qua DuckDuckGo HTML Engine
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "vi-VN,vi;q=0.9"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        snippets = re.findall(r'<a[^>]*class="result__snippet[^"]*"[^>]*>(.*?)</a>', html, re.DOTALL)
        if snippets:
            combined = ""
            for s in snippets[:2]:
                clean = re.sub(r'<[^>]+>', '', s)
                clean = html_lib.unescape(clean)
                clean = re.sub(r'\s+', ' ', clean).strip()
                if len(clean) > 25:
                    combined += clean + " "

            combined = combined.strip()
            # Lấy 2 câu đầu tiên chứa số liệu
            sentences = [st.strip() for st in re.split(r'[.!?]\s+', combined) if len(st.strip()) > 15]
            if len(sentences) >= 2:
                return f"{sentences[0]}. {sentences[1]}."
            return combined[:200]
    except Exception as e:
        print(f"Lỗi: {e}")
    return ""

def speak_test(text):
    print(f"[2/3] Dữ liệu thu thập được:\n-> \"{text}\"")
    print("[3/3] Đang phát giọng nói qua loa...")
    temp_file = os.path.join(os.environ.get("TEMP", "C:\\Temp"), "test_search.mp3")

    async def _gen():
        comm = edge_tts.Communicate(f"Thông tin cập nhật: {text}", "vi-VN-HoaiMyNeural")
        await comm.save(temp_file)

    asyncio.run(_gen())

    vlc_paths = [r"C:\Program Files\VideoLAN\VLC\vlc.exe", r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe"]
    for vlc in vlc_paths:
        if os.path.exists(vlc):
            subprocess.run([vlc, "-I", "null", "--play-and-exit", temp_file])
            break
    try: os.remove(temp_file)
    except: pass
    print("-> XONG!")

if __name__ == "__main__":
    result = get_live_answer("giá vàng hôm nay sjc 9999")
    if result:
        speak_test(result)
    else:
        print("Không tìm thấy dữ liệu!")