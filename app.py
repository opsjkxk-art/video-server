from flask import Flask, request, jsonify, send_file
import subprocess
import os
import uuid
import threading
import requests

app = Flask(__name__)
WORK_DIR = "/tmp/videos"
os.makedirs(WORK_DIR, exist_ok=True)

def delete_after_delay(path, delay=600):
    import time
    time.sleep(delay)
    if os.path.exists(path):
        os.remove(path)

@app.route('/health', methods=['GET'])
def health():
    return jsonify({"status": "ok"})

@app.route('/create_video', methods=['POST'])
def create_video():
    data = request.json
    job_id = str(uuid.uuid4())
    job_dir = os.path.join(WORK_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)

    image_urls = data.get('images', [])
    audio_url = data.get('audioUrl', '')
    duration_per_image = data.get('durationPerImage', 8)

    if not image_urls or not audio_url:
        return jsonify({"status": "error", "error": "images and audioUrl are required"}), 400

    try:
        # Download images
        image_paths = []
        for i, url in enumerate(image_urls):
            img_path = os.path.join(job_dir, f"img_{i}.jpg")
            r = requests.get(url, timeout=30)
            with open(img_path, 'wb') as f:
                f.write(r.content)
            image_paths.append(img_path)

        # Download audio
        audio_path = os.path.join(job_dir, "audio.mp3")
        r = requests.get(audio_url, timeout=60)
        with open(audio_path, 'wb') as f:
            f.write(r.content)

        # Create concat file for images
        concat_file = os.path.join(job_dir, "concat.txt")
        with open(concat_file, 'w') as f:
            for img_path in image_paths:
                f.write(f"file '{img_path}'\n")
                f.write(f"duration {duration_per_image}\n")
            f.write(f"file '{image_paths[-1]}'\n")

        # Create video from images
        video_silent = os.path.join(job_dir, "silent.mp4")
        cmd_video = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", concat_file,
            "-vf", "scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2:black",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-r", "24",
            video_silent
        ]
        subprocess.run(cmd_video, capture_output=True, check=True, timeout=120)

        # Merge video + audio
        output_path = os.path.join(job_dir, "final.mp4")
        cmd_merge = [
            "ffmpeg", "-y",
            "-i", video_silent,
            "-i", audio_path,
            "-c:v", "copy",
            "-c:a", "aac",
            "-shortest",
            output_path
        ]
        subprocess.run(cmd_merge, capture_output=True, check=True, timeout=120)

        threading.Thread(target=delete_after_delay, args=(job_dir,), daemon=True).start()

        return jsonify({
            "status": "success",
            "videoUrl": f"/download_video/{job_id}",
            "jobId": job_id
        })

    except subprocess.CalledProcessError as e:
        return jsonify({"status": "error", "error": e.stderr.decode()[-500:]}), 500
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500

@app.route('/download_video/<job_id>', methods=['GET'])
def download_video(job_id):
    path = os.path.join(WORK_DIR, job_id, "final.mp4")
    if not os.path.exists(path):
        return jsonify({"error": "File not found"}), 404
    return send_file(path, mimetype='video/mp4', as_attachment=True, download_name="story.mp4")

@app.route('/clip', methods=['POST'])
def clip():
    data = request.json
    video_url = data.get('videoUrl')
    start_time = int(data.get('startTime', 30))
    duration = int(data.get('duration', 60))
    output_name = data.get('outputName', str(uuid.uuid4()))

    if not video_url:
        return jsonify({"status": "error", "error": "videoUrl is required"}), 400

    out_path = os.path.join(WORK_DIR, f"{output_name}.mp4")
    end_time = start_time + duration

    cmd = [
        "yt-dlp",
        "--download-sections", f"*{start_time}-{end_time}",
        "--merge-output-format", "mp4",
        "-f", "bestvideo[height<=720]+bestaudio/best[height<=720]",
        "--no-playlist",
        "-o", out_path,
        video_url
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if result.returncode != 0:
            return jsonify({"status": "error", "error": result.stderr[-500:]}), 500
        threading.Thread(target=delete_after_delay, args=(out_path,), daemon=True).start()
        return jsonify({"status": "success", "clipUrl": f"/download/{output_name}"})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500

@app.route('/download/<name>', methods=['GET'])
def download(name):
    path = os.path.join(WORK_DIR, f"{name}.mp4")
    if not os.path.exists(path):
        return jsonify({"error": "File not found"}), 404
    return send_file(path, mimetype='video/mp4', as_attachment=True, download_name=f"{name}.mp4")

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
