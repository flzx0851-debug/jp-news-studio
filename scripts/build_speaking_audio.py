#!/usr/bin/env python3
"""
Synthesizes each sentence of lessons.json individually using edge-tts
(dual Japanese neural voices: NanamiNeural & KeitaNeural), measures exact
millisecond duration with ffprobe, concatenates into ./audio/{id}.mp3 with
0.35s clean pauses, and writes exact start/end timestamps back into lessons.json!

Resumable: skips lessons that already have audioReady=True and an existing MP3.
Default --max-per-run 35 keeps each GitHub Actions job fast and safe.
"""
import argparse
import asyncio
import json
import os
import subprocess
import tempfile
import edge_tts

VOICE_A = "ja-JP-NanamiNeural"
VOICE_B = "ja-JP-KeitaNeural"
PAUSE_SEC = 0.35


def probe_duration(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ]).decode().strip()
    return float(out)


async def synth_one(text, voice, out_path):
    comm = edge_tts.Communicate(text=text, voice=voice, rate="+0%")
    await comm.save(out_path)


def make_silence(path, sec):
    subprocess.check_call([
        "ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono",
        "-t", f"{sec:.3f}", "-b:a", "48k", path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def build_lesson_audio(lesson, audio_dir, tmp_dir):
    lid = lesson["id"]
    out_mp3 = os.path.join(audio_dir, f"{lid}.mp3")
    sil_mp3 = os.path.join(tmp_dir, "sil.mp3")
    if not os.path.exists(sil_mp3):
        make_silence(sil_mp3, PAUSE_SEC)

    speakers = lesson.get("speakers") or []
    concat_lines = []
    cur_t = 0.0

    for i, s in enumerate(lesson["sentences"]):
        spk = s.get("speaker", "")
        if len(speakers) >= 2 and spk == speakers[1]:
            voice = VOICE_B
        else:
            voice = VOICE_A
        seg = os.path.join(tmp_dir, f"{lid}_{i}.mp3")
        await synth_one(s["ja"], voice, seg)
        # Re-encode mono 24kHz 48k so concat stream parameters match identically
        seg_norm = os.path.join(tmp_dir, f"{lid}_{i}_n.mp3")
        subprocess.check_call([
            "ffmpeg", "-y", "-i", seg, "-ac", "1", "-ar", "24000", "-b:a", "48k", seg_norm
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dur = probe_duration(seg_norm)
        s["start"] = round(cur_t, 3)
        s["end"] = round(cur_t + dur, 3)
        cur_t += dur
        concat_lines.append(f"file '{seg_norm}'")
        if i < len(lesson["sentences"]) - 1:
            concat_lines.append(f"file '{sil_mp3}'")
            cur_t += PAUSE_SEC

    list_file = os.path.join(tmp_dir, f"{lid}.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        f.write("\n".join(concat_lines) + "\n")

    subprocess.check_call([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file,
        "-ac", "1", "-ar", "24000", "-b:a", "48k", out_mp3
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    lesson["duration"] = round(probe_duration(out_mp3), 2)
    lesson["audioUrl"] = f"./audio/{lid}.mp3"
    lesson["audioReady"] = True
    print(f"OK {lid}: {lesson['duration']}s ({len(lesson['sentences'])} sentences exact)")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lessons", default="lessons.json")
    ap.add_argument("--audio-dir", default="audio")
    ap.add_argument("--max-per-run", type=int, default=35)
    args = ap.parse_args()

    os.makedirs(args.audio_dir, exist_ok=True)
    with open(args.lessons, "r", encoding="utf-8") as f:
        lessons = json.load(f)

    built = 0
    with tempfile.TemporaryDirectory() as tmp_dir:
        for lesson in lessons:
            out_mp3 = os.path.join(args.audio_dir, f"{lesson['id']}.mp3")
            if lesson.get("audioReady") and os.path.exists(out_mp3):
                continue
            await build_lesson_audio(lesson, args.audio_dir, tmp_dir)
            built += 1
            if built % 5 == 0:
                with open(args.lessons, "w", encoding="utf-8") as f:
                    json.dump(lessons, f, ensure_ascii=False)
            if built >= args.max_per_run:
                break

    with open(args.lessons, "w", encoding="utf-8") as f:
        json.dump(lessons, f, ensure_ascii=False)
    remaining = sum(1 for x in lessons if not x.get("audioReady"))
    print(f"Built {built} lessons this run. Remaining: {remaining}/{len(lessons)}")


if __name__ == "__main__":
    asyncio.run(main())
