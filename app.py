from flask import Flask, request, jsonify, send_file
import subprocess
import os
import uuid
import threading
 
app = Flask(__name__)
WORK_DIR = "/tmp/videos"
os.makedirs(WORK_DIR, exist_ok=True)
 
def delete_after_delay(path, delay=600):
    import time
    time.sleep(delay)
    try:
        if os.path.isdir(path):
            import shutil
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
    except:
        pass
 
@app.route('/health', methods=['GET'])
def health():
    return jsonify({"status": "ok"})
 
@app.route('/create_video', methods=['POST'])
def create_video():
    # Get image URLs from form or JSON
    if request.content_type and 'multipart' in request.content_type:
        image_urls_str = request.form.get('images', '[]')
        import json
        image_urls = json.loads(image_urls_str)
        duration_per_image = int(request.form.get('durationPerImage', 8))
        audio_file = request.files.get('audio')
    else:
        data = request.json or {}
        image_urls = data.get('images', [])
        duration_per_image = data.get('durationPerImage', 8)
        audio_file = None
 
    if not image_urls:
        return jsonify({"status": "error", "error": "images required"}), 400
 
    job_id = str(uuid.uuid4())
    job_dir = os.path.join(WORK_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
 
    try:
        import requests as req
 
        # Download images
        image_paths = []
        for i, url in enumerate(image_urls):
            img_path = os.path.join(job_dir, f"img_{i}.png")
            r = req.get(url, timeout=30)
            with open(img_path, 'wb') as f:
                f.write(r.content)
            image_paths.append(img_path)
 
        # Save audio
        audio_path = os.path.join(job_dir, "audio.mp3")
        if audio_file:
            audio_file.save(audio_path)
        else:
            # Try to get audio URL from JSON
            data = request.json or {}
            audio_url = data.get('audioUrl', '')
            if audio_url:
                r = req.get(audio_url, timeout=60)
                with open(audio_path, 'wb') as f:
                    f.write(r.content)
            else:
                return jsonify({"status": "error", "error": "audio required"}), 400
 
        # Create concat file
        concat_file = os.path.join(job_dir, "concat.txt")
        with open(concat_file, 'w') as f:
            for img_path in image_paths:
                f.write(f"file '{img_path}'\n")
                f.write(f"duration {duration_per_image}\n")
            f.write(f"file '{image_paths[-1]}'\n")
 
        # Create silent video
        video_silent = os.path.join(job_dir, "silent.mp4")
        subprocess.run([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", concat_file,
            "-vf", "scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2:black",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "24",
            video_silent
        ], capture_output=True, check=True, timeout=120)
 
        # Merge with audio
        output_path = os.path.join(job_dir, "final.mp4")
        subprocess.run([
            "ffmpeg", "-y",
            "-i", video_silent, "-i", audio_path,
            "-c:v", "copy", "-c:a", "aac", "-shortest",
            output_path
        ], capture_output=True, check=True, timeout=120)
 
        threading.Thread(target=delete_after_delay, args=(job_dir,), daemon=True).start()
 
        return jsonify({
            "status": "success",
            "videoUrl": f"/download_video/{job_id}",
            "jobId": job_id
        })
 
    except subprocess.CalledProcessError as e:
        return jsonify({"status": "error", "error": e.stderr.decode()[-800:]}), 500
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500
 
@app.route('/upload_audio', methods=['POST'])
def upload_audio():
    """Upload audio file and return a URL to use in create_video"""
    audio_file = request.files.get('audio') or request.files.get('file')
    if not audio_file:
        return jsonify({"error": "No audio file"}), 400
    
    file_id = str(uuid.uuid4())
    audio_dir = os.path.join(WORK_DIR, "uploads")
    os.makedirs(audio_dir, exist_ok=True)
    audio_path = os.path.join(audio_dir, f"{file_id}.mp3")
    audio_file.save(audio_path)
    
    threading.Thread(target=delete_after_delay, args=(audio_path,), daemon=True).start()
    
    return jsonify({
        "status": "success",
        "audioUrl": f"/get_audio/{file_id}",
        "fileId": file_id
    })
 
@app.route('/get_audio/<file_id>', methods=['GET'])
def get_audio(file_id):
    path = os.path.join(WORK_DIR, "uploads", f"{file_id}.mp3")
    if not os.path.exists(path):
        return jsonify({"error": "Not found"}), 404
    return send_file(path, mimetype='audio/mpeg')
 
@app.route('/download_video/<job_id>', methods=['GET'])
def download_video(job_id):
    path = os.path.join(WORK_DIR, job_id, "final.mp4")
    if not os.path.exists(path):
        return jsonify({"error": "File not found"}), 404
    return send_file(path, mimetype='video/mp4', as_attachment=True, download_name="story.mp4")
 
@app.route('/clip', methods=['POST'])
def clip():
    data = request.json or {}
    video_url = data.get('videoUrl')
    start_time = int(data.get('startTime', 30))
    duration = int(data.get('duration', 60))
    output_name = data.get('outputName', str(uuid.uuid4()))
 
    if not video_url:
        return jsonify({"status": "error", "error": "videoUrl is required"}), 400
 
    out_path = os.path.join(WORK_DIR, f"{output_name}.mp4")
    end_time = start_time + duration
 
    try:
        result = subprocess.run([
            "yt-dlp",
            "--download-sections", f"*{start_time}-{end_time}",
            "--merge-output-format", "mp4",
            "-f", "bestvideo[height<=720]+bestaudio/best[height<=720]",
            "--no-playlist", "-o", out_path, video_url
        ], capture_output=True, text=True, timeout=180)
 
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
