import os
import json
import time
import asyncio
import urllib.parse
import subprocess
import requests
import edge_tts
from google import genai
from google.genai import types

TOPIC = os.environ.get("INPUT_TOPIC", "Asal usul legenda Danau Toba")
STYLE = os.environ.get("INPUT_STYLE", "2D dark folklore illustration, cinematic lighting, highly detailed, vertical 9:16")
VOICE = os.environ.get("INPUT_VOICE", "id-ID-ArdiNeural")

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

# --- AGEN 1 & 2: DIRECTOR & WRITER ---
def director_and_writer(topic):
    print(f"[Director & Writer] Merancang naskah untuk topik: {topic}")
    prompt = f"""
    Buatkan naskah video pendek (Shorts/Reels) berdurasi sekitar 45-60 detik tentang: "{topic}".
    Bagi menjadi 6 adegan (scenes).
    Untuk setiap adegan, berikan:
    1. "narration": Kalimat narasi bahasa Indonesia yang natural, tajam, dan mengalir untuk dibacakan voiceover (maksimal 2 kalimat per adegan).
    2. "visual_prompt": Deskripsi adegan visual dalam bahasa Inggris yang spesifik (objek, ekspresi, aksi, latar tempat) tanpa memasukkan gaya gambar karena akan ditambahkan otomatis.
    """
    
    response = client.models.generate_content(
        model="gemini-2.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema={
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "scene_number": {"type": "INTEGER"},
                        "narration": {"type": "STRING"},
                        "visual_prompt": {"type": "STRING"},
                    },
                    "required": ["scene_number", "narration", "visual_prompt"],
                },
            },
        ),
    )
    return json.loads(response.text)

# --- AGEN 3 & 4: CHARACTER DESIGNER & ANIMATOR ---
def generate_image(scene_num, visual_prompt, style):
    print(f"[Character Designer & Animator] Membuat visual adegan {scene_num}...")
    full_prompt = f"{style}, {visual_prompt}, no text, no watermark"
    encoded_prompt = urllib.parse.quote(full_prompt)
    url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=720&height=1280&nologo=true&seed=42"
    
    img_path = f"scene_{scene_num}.jpg"
    for attempt in range(3):
        try:
            res = requests.get(url, timeout=60)
            if res.status_code == 200 and len(res.content) > 5000:
                with open(img_path, "wb") as f:
                    f.write(res.content)
                return img_path
        except Exception as e:
            print(f"Percobaan {attempt+1} gagal untuk adegan {scene_num}: {e}")
        time.sleep(3)
    raise RuntimeError(f"Gagal mengunduh gambar untuk adegan {scene_num} setelah 3 kali percobaan.")

# --- AGEN 5: EDITOR (TTS + SUBTITLE SRT + FFMPEG) ---
def format_srt_time(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds - int(seconds)) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"

async def generate_voice_and_srt(scene_num, text, voice):
    audio_path = f"audio_{scene_num}.mp3"
    srt_path = f"sub_{scene_num}.srt"
    communicate = edge_tts.Communicate(text, voice)
    
    words = []
    with open(audio_path, "wb") as audio_file:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start_sec = chunk["offset"] / 10_000_000
                dur_sec = chunk["duration"] / 10_000_000
                words.append({
                    "word": chunk["text"],
                    "start": start_sec,
                    "end": start_sec + dur_sec
                })

    chunks = [words[i:i+3] for i in range(0, len(words), 3)]
    with open(srt_path, "w", encoding="utf-8") as srt_file:
        for idx, group in enumerate(chunks, start=1):
            start_t = format_srt_time(group[0]["start"])
            end_t = format_srt_time(group[-1]["end"] + 0.1)
            phrase = " ".join(w["word"] for w in group).upper()
            srt_file.write(f"{idx}\n{start_t} --> {end_t}\n{phrase}\n\n")

    return audio_path, srt_path

def get_audio_duration(audio_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return float(result.stdout.strip())

def create_scene_clip(scene_num, img_path, audio_path, srt_path):
    print(f"[Editor] Merender klip + subtitle adegan {scene_num}...")
    duration = get_audio_duration(audio_path) + 0.3
    frames = int(duration * 30)
    clip_path = f"clip_{scene_num}.mp4"
    
    sub_style = "FontName=DejaVu Sans,FontSize=16,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=120"
    
    vf = (
        f"scale=1440:2560,"
        f"zoompan=z='min(zoom+0.0008,1.15)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=720x1280:fps=30,"
        f"subtitles={srt_path}:force_style='{sub_style}',"
        f"format=yuv420p"
    )
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path, "-i", audio_path,
        "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
        "-b:a", "128k", "-t", str(duration), clip_path
    ]
    subprocess.run(cmd, check=True)
    return clip_path

async def main():
    scenes = director_and_writer(TOPIC)
    clip_files = []
    
    for s in scenes:
        num = s["scene_number"]
        img = generate_image(num, s["visual_prompt"], STYLE)
        aud, srt = await generate_voice_and_srt(num, s["narration"], VOICE)
        clip = create_scene_clip(num, img, aud, srt)
        clip_files.append(clip)
        
    print("[Editor] Menggabungkan seluruh adegan menjadi final_video.mp4...")
    with open("concat_list.txt", "w") as f:
        for c in clip_files:
            f.write(f"file '{c}'\n")
            
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", "concat_list.txt", "-c", "copy", "final_video.mp4"
    ], check=True)
    print("Selesai! Video dengan subtitle berhasil dibuat: final_video.mp4")

if __name__ == "__main__":
    asyncio.run(main())
