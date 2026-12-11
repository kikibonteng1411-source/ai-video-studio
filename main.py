import os
import json
import time
import asyncio
import urllib.parse
import subprocess
import requests
import edge_tts
from groq import Groq

TOPIC = os.environ.get("INPUT_TOPIC", "Asal usul legenda Danau Toba")
STYLE = os.environ.get("INPUT_STYLE", "2D dark folklore illustration, cinematic lighting, vertical 9:16")
VOICE = os.environ.get("INPUT_VOICE", "id-ID-ArdiNeural")

client = Groq(api_key=os.environ["GROQ_API_KEY"])

# --- AGEN 1 & 2: DIRECTOR & WRITER ---
def director_and_writer(topic):
    print(f"[Director & Writer] Merancang naskah untuk topik: {topic}")
    prompt = f"""
    Buatkan naskah video pendek (Shorts/Reels) berdurasi sekitar 45-60 detik tentang: "{topic}".
    Bagi menjadi 6 adegan (scenes).
    Balas HANYA dalam format JSON object dengan key "scenes" berisi array 6 objek.
    Setiap objek dalam array wajib memiliki key:
    1. "scene_number": angka 1 sampai 6
    2. "narration": Kalimat narasi bahasa Indonesia yang natural, tajam, dan mengalir untuk dibacakan narator (maksimal 2 kalimat pendek per adegan, tanpa emoji atau tanda baca aneh).
    3. "visual_prompt": Deskripsi adegan visual dalam bahasa Inggris yang spesifik (objek, aksi, pencahayaan, komposisi) tanpa menyebut gaya gambar atau teks.
    """

    response = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "system", "content": "Kamu adalah sutradara dan penulis naskah video pendek profesional. Selalu keluarkan JSON valid sesuai skema yang diminta."},
            {"role": "user", "content": prompt}
        ],
        response_format={"type": "json_object"},
        temperature=0.7
    )
    data = json.loads(response.choices[0].message.content)
    return data["scenes"]

# --- AGEN 3 & 4: CHARACTER DESIGNER & ANIMATOR ---
def generate_image(scene_num, visual_prompt, style):
    print(f"[Character Designer & Animator] Membuat visual adegan {scene_num}...")
    full_prompt = f"{style}, {visual_prompt}, no text, no watermark"
    encoded_prompt = urllib.parse.quote(full_prompt)
    img_path = f"scene_{scene_num}.jpg"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    models = ["flux", "turbo"]

    for attempt in range(6):
        chosen_model = models[attempt % len(models)]
        seed = (scene_num * 42) + attempt
        url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=720&height=1280&model={chosen_model}&nologo=true&seed={seed}"
        try:
            res = requests.get(url, headers=headers, timeout=90)
            if res.status_code == 200 and len(res.content) > 5000:
                with open(img_path, "wb") as f:
                    f.write(res.content)
                time.sleep(4)
                return img_path
            else:
                print(f"Percobaan {attempt+1} ({chosen_model}) adegan {scene_num} gagal: status {res.status_code}, ukuran {len(res.content)}")
        except Exception as e:
            print(f"Percobaan {attempt+1} ({chosen_model}) adegan {scene_num} eror: {e}")
        time.sleep(5 + (attempt * 3))

    prev_img = f"scene_{scene_num - 1}.jpg"
    if scene_num > 1 and os.path.exists(prev_img):
        print(f"[Peringatan] Menggunakan gambar adegan {scene_num - 1} sebagai cadangan untuk adegan {scene_num}.")
        with open(prev_img, "rb") as src, open(img_path, "wb") as dst:
            dst.write(src.read())
        return img_path

    raise RuntimeError(f"Gagal mengunduh gambar untuk adegan {scene_num}")

# --- AGEN 5: VOICE ACTOR & SUBTITLE GENERATOR ---
def format_srt_time(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    return f"{hrs:02}:{mins:02}:{secs:02},{millis:03}"

async def generate_voice_and_subs(scene_num, text, voice):
    print(f"[Voice Actor] Merekam suara & membuat subtitle adegan {scene_num}...")
    audio_path = f"scene_{scene_num}.mp3"
    srt_path = f"scene_{scene_num}.srt"

    communicate = edge_tts.Communicate(text, voice)
    word_timings = []

    with open(audio_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start_sec = chunk["offset"] / 10_000_000
                dur_sec = chunk["duration"] / 10_000_000
                word_timings.append((start_sec, start_sec + dur_sec, chunk["text"]))

    srt_entries = []
    if word_timings:
        for i in range(0, len(word_timings), 3):
            group = word_timings[i:i+3]
            start_t = group[0][0]
            end_t = group[-1][1]
            phrase = " ".join(w[2] for w in group).upper()
            srt_entries.append(f"{len(srt_entries)+1}\n{format_srt_time(start_t)} --> {format_srt_time(end_t)}\n{phrase}\n")
    else:
        dur = get_audio_duration(audio_path)
        words = text.split()
        chunks = [" ".join(words[i:i+3]).upper() for i in range(0, len(words), 3)]
        step = dur / max(len(chunks), 1)
        for idx, phrase in enumerate(chunks):
            srt_entries.append(f"{idx+1}\n{format_srt_time(idx*step)} --> {format_srt_time((idx+1)*step)}\n{phrase}\n")

    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_entries))

    return audio_path, srt_path

# --- AGEN 6: VIDEO EDITOR ---
def get_audio_duration(audio_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return float(result.stdout.strip())

def create_scene_clip(scene_num, img_path, audio_path, srt_path):
    print(f"[Video Editor] Merakit klip adegan {scene_num} dengan efek gerak & subtitle...")
    clip_path = f"clip_{scene_num}.mp4"
    duration = get_audio_duration(audio_path) + 0.3
    frames = int(duration * 30)

    vf_filter = (
        f"scale=1440:2560,"
        f"zoompan=z='min(zoom+0.0012,1.15)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=720x1280:fps=30,"
        f"subtitles={srt_path}:force_style='FontName=DejaVu Sans,FontSize=15,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=75'"
    )

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", img_path,
        "-i", audio_path,
        "-vf", vf_filter,
        "-c:v", "libx264", "-t", str(duration), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest",
        clip_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return clip_path

def merge_clips(clip_paths, output_path="final_video.mp4"):
    print("[Video Editor] Menggabungkan semua adegan menjadi video akhir...")
    with open("concat_list.txt", "w") as f:
        for path in clip_paths:
            f.write(f"file '{path}'\n")

    cmd = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", "concat_list.txt", "-c", "copy", output_path
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[Selesai] Video akhir siap: {output_path}")

# --- EKSEKUSI UTAMA ---
async def main():
    scenes = director_and_writer(TOPIC)
    clip_paths = []

    for scene in scenes:
        num = scene["scene_number"]
        narration = scene["narration"]
        visual = scene["visual_prompt"]

        img_path = generate_image(num, visual, STYLE)
        audio_path, srt_path = await generate_voice_and_subs(num, narration, VOICE)
        clip_path = create_scene_clip(num, img_path, audio_path, srt_path)
        clip_paths.append(clip_path)

    merge_clips(clip_paths, "final_video.mp4")

if __name__ == "__main__":
    asyncio.run(main())
