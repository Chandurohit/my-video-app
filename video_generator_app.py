#!/usr/bin/env python3
"""
Video Generator Web Application
A web app that automatically generates typewriter-effect videos from text and audio
"""

from flask import Flask, render_template, request, jsonify, send_file
import os
import subprocess
import json
import uuid
from pathlib import Path
from werkzeug.utils import secure_filename
import threading
import time

app = Flask(__name__)

# Configuration
UPLOAD_FOLDER = 'uploads'
OUTPUT_FOLDER = 'outputs'
ALLOWED_EXTENSIONS = {'mp3', 'wav', 'm4a', 'ogg'}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['OUTPUT_FOLDER'] = OUTPUT_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max file size

# Store job status
jobs = {}


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def get_audio_duration(audio_file):
    """Get the duration of an audio file."""
    cmd = [
        'ffprobe',
        '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'json',
        audio_file
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    data = json.loads(result.stdout)
    return float(data['format']['duration'])


def create_word_by_word_typewriter(text, audio_file, output_file, 
                                   bg_color="black", text_color="white", 
                                   font_size=32):
    """Create video with word-by-word typewriter effect."""
    
    # Get audio duration
    duration = get_audio_duration(audio_file)
    
    # Split into words
    words = text.split()
    time_per_word = duration / len(words) if words else 1
    
    # Create segments
    segments = []
    current_text = ""
    
    for i, word in enumerate(words):
        if i > 0:
            current_text += " "
        current_text += word
        
        start_time = i * time_per_word
        end_time = (i + 1) * time_per_word
        
        segments.append({
            'text': current_text,
            'start': start_time,
            'end': end_time
        })
    
    if segments:
        segments[-1]['end'] = duration
    
    # Create SRT file
    srt_file = f"/tmp/{uuid.uuid4()}.srt"
    with open(srt_file, 'w', encoding='utf-8') as f:
        for i, seg in enumerate(segments, 1):
            start_time = format_srt_time(seg['start'])
            end_time = format_srt_time(seg['end'])
            
            text_wrapped = wrap_text_for_display(seg['text'], max_chars=45)
            text_wrapped = text_wrapped.replace('\n', '\\N')
            
            f.write(f"{i}\n")
            f.write(f"{start_time} --> {end_time}\n")
            f.write(f"{text_wrapped}\n\n")
    
    # Create video
    subtitle_style = (
        f"FontName=Arial,FontSize={font_size},PrimaryColour=&H{color_to_hex(text_color)},"
        f"OutlineColour=&H40000000,BorderStyle=3,Outline=1,Shadow=0,"
        f"MarginV=60,MarginL=50,MarginR=50,Alignment=2"
    )
    
    cmd = [
        'ffmpeg',
        '-f', 'lavfi',
        '-i', f'color=c={bg_color}:s=1080x1920:d={duration}',
        '-i', audio_file,
        '-vf', f"subtitles={srt_file}:force_style='{subtitle_style}'",
        '-c:v', 'libx264',
        '-c:a', 'aac',
        '-pix_fmt', 'yuv420p',
        '-shortest',
        '-y',
        output_file
    ]
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    # Clean up
    if os.path.exists(srt_file):
        os.remove(srt_file)
    
    return result.returncode == 0


def wrap_text_for_display(text, max_chars=45):
    """Wrap text to multiple lines."""
    words = text.split()
    lines = []
    current_line = []
    current_length = 0
    
    for word in words:
        word_length = len(word) + 1
        if current_length + word_length > max_chars and current_line:
            lines.append(' '.join(current_line))
            current_line = [word]
            current_length = word_length
        else:
            current_line.append(word)
            current_length += word_length
    
    if current_line:
        lines.append(' '.join(current_line))
    
    return '\n'.join(lines)


def format_srt_time(seconds):
    """Convert seconds to SRT time format."""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds % 1) * 1000)
    
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def color_to_hex(color):
    """Convert color name to hex."""
    colors = {
        'white': 'FFFFFF',
        'yellow': 'FFFF00',
        'red': 'FF0000',
        'green': '00FF00',
        'blue': '0000FF',
        'black': '000000'
    }
    return colors.get(color.lower(), 'FFFFFF')


def generate_video_task(job_id, text, audio_path, settings):
    """Background task to generate video."""
    try:
        jobs[job_id]['status'] = 'processing'
        jobs[job_id]['progress'] = 'Generating video...'
        
        output_path = os.path.join(
            app.config['OUTPUT_FOLDER'], 
            f"{job_id}.mp4"
        )
        
        success = create_word_by_word_typewriter(
            text=text,
            audio_file=audio_path,
            output_file=output_path,
            bg_color=settings.get('bg_color', 'black'),
            text_color=settings.get('text_color', 'white'),
            font_size=int(settings.get('font_size', 32))
        )
        
        if success:
            jobs[job_id]['status'] = 'completed'
            jobs[job_id]['output_file'] = output_path
            jobs[job_id]['progress'] = 'Video ready!'
        else:
            jobs[job_id]['status'] = 'failed'
            jobs[job_id]['error'] = 'Failed to generate video'
            
    except Exception as e:
        jobs[job_id]['status'] = 'failed'
        jobs[job_id]['error'] = str(e)


@app.route('/')
def index():
    """Serve the main page."""
    return render_template('index.html')


@app.route('/generate', methods=['POST'])
def generate():
    """Handle video generation request."""
    try:
        # Get form data
        text = request.form.get('text', '').strip()
        if not text:
            return jsonify({'error': 'Text is required'}), 400
        
        # Check if audio file is uploaded
        if 'audio' not in request.files:
            return jsonify({'error': 'Audio file is required'}), 400
        
        audio_file = request.files['audio']
        if audio_file.filename == '':
            return jsonify({'error': 'No audio file selected'}), 400
        
        if not allowed_file(audio_file.filename):
            return jsonify({'error': 'Invalid audio file format'}), 400
        
        # Get settings
        settings = {
            'bg_color': request.form.get('bg_color', 'black'),
            'text_color': request.form.get('text_color', 'white'),
            'font_size': request.form.get('font_size', 32)
        }
        
        # Create unique job ID
        job_id = str(uuid.uuid4())
        
        # Save audio file
        filename = secure_filename(audio_file.filename)
        audio_path = os.path.join(
            app.config['UPLOAD_FOLDER'], 
            f"{job_id}_{filename}"
        )
        audio_file.save(audio_path)
        
        # Initialize job
        jobs[job_id] = {
            'status': 'queued',
            'progress': 'Starting...',
            'created_at': time.time()
        }
        
        # Start background task
        thread = threading.Thread(
            target=generate_video_task,
            args=(job_id, text, audio_path, settings)
        )
        thread.start()
        
        return jsonify({
            'job_id': job_id,
            'message': 'Video generation started'
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/status/<job_id>')
def get_status(job_id):
    """Get job status."""
    if job_id not in jobs:
        return jsonify({'error': 'Job not found'}), 404
    
    job = jobs[job_id]
    response = {
        'status': job['status'],
        'progress': job.get('progress', '')
    }
    
    if job['status'] == 'failed':
        response['error'] = job.get('error', 'Unknown error')
    
    return jsonify(response)


@app.route('/download/<job_id>')
def download(job_id):
    """Download generated video."""
    if job_id not in jobs:
        return jsonify({'error': 'Job not found'}), 404
    
    job = jobs[job_id]
    
    if job['status'] != 'completed':
        return jsonify({'error': 'Video not ready'}), 400
    
    output_file = job.get('output_file')
    if not output_file or not os.path.exists(output_file):
        return jsonify({'error': 'Video file not found'}), 404
    
    return send_file(
        output_file,
        as_attachment=True,
        download_name=f'video_{job_id}.mp4',
        mimetype='video/mp4'
    )


@app.route('/cleanup', methods=['POST'])
def cleanup():
    """Clean up old files."""
    try:
        current_time = time.time()
        cleaned = 0
        
        for job_id, job in list(jobs.items()):
            # Remove jobs older than 1 hour
            if current_time - job.get('created_at', 0) > 3600:
                # Delete files
                output_file = job.get('output_file')
                if output_file and os.path.exists(output_file):
                    os.remove(output_file)
                
                del jobs[job_id]
                cleaned += 1
        
        return jsonify({'message': f'Cleaned {cleaned} old jobs'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


if __name__ == '__main__':
    print("🚀 Video Generator Server Starting...")
    print("📱 Open http://localhost:5000 in your browser")
    app.run(debug=True, host='0.0.0.0', port=5000)