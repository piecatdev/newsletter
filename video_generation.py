import os
import fal_client
import requests
import mimetypes
from dotenv import load_dotenv
import logging as log 
import re


DEFAULT_VISION_ENDPOINT = "openrouter/router/vision"
DEFAULT_VISION_MODEL = "google/gemini-2.5-flash" 
DEFAULT_VIDEO_ENDPOINT = "fal-ai/ltx-2.3/image-to-video/fast"
REQUEST_TIMEOUT = (10, 180)
ALLOWED_DURATIONS = [6, 8, 10, 12, 14, 16, 18, 20]
SAFE_FALLBACK_PROMPT = (
    "Animate only the visible subject in the provided image with subtle realistic camera motion. "
    "Keep the same objects, people, setting, colors, logos, and text exactly as shown. "
    "Do not introduce new objects, new people, new locations, or fictional details."
)


DEFAULT_VOICE_ID = "b8jhBTcGAq4kQGWmKprT" 
ELEVENLABS_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"

load_dotenv()

def build_vision_prompt(user_hint=None):
    prompt = (
        "Create a concise prompt for an image-to-video model using ONLY what is visible in the image. "
        "Do not infer brands, locations, events, identities, materials, prices, dates, people, or context unless clearly visible. "
        "Do not add new objects, new people, extra hands, extra text, labels, logos, backgrounds, props, or decorations. "
        "Prefer subtle realistic motion: gentle camera movement, light parallax, natural reflections, and stable framing. "
        "If a detail is uncertain, describe it generically as 'the visible subject'. "
        "Output only the final prompt in English, maximum 45 words."
    )
    if user_hint:
        prompt += (
            "\nUser instruction to respect only if it does not require inventing unseen content: "
            f"{user_hint}"
        )
    return prompt

def sanitize_generated_prompt(generated_prompt):
    if not generated_prompt:
        return SAFE_FALLBACK_PROMPT

    text = " ".join(str(generated_prompt).split())
    forbidden_patterns = [
        r"\b(add|adds|adding|introduce|introduces|create|creates|spawn|appears|emerge|materialize)\b",
        r"\bnew (object|objects|person|people|character|characters|background|scene|location|logo|text)\b",
        r"\bfictional\b",
    ]
    if len(text.split()) > 70 or any(re.search(pattern, text, re.IGNORECASE) for pattern in forbidden_patterns):
        log.warning("Vision prompt looked unsafe or too verbose; using conservative fallback.")
        return SAFE_FALLBACK_PROMPT

    return text

def normalize_duration(duration):
    try:
        duration = int(round(float(duration)))
    except (TypeError, ValueError):
        duration = 6

    for allowed in ALLOWED_DURATIONS:
        if duration <= allowed:
            return allowed
    return ALLOWED_DURATIONS[-1]

def generate_video_single(image_path, duration, output_path, prompt=None, model_endpoint=DEFAULT_VIDEO_ENDPOINT, test_mode = False):
    """
    Generates a single video with specific parameters.
    """
    if not os.path.exists(image_path):
        log.error("Image not found")

    log.info(f"\nProcessing: {image_path}")

    try:
        # Upload Image
        log.info("  [1/4] Uploading image to Fal.ai storage...")
        image_url = fal_client.upload_file(image_path)
        
        # Vision Model 
        log.info("  [2/4] Analyzing image with Vision model...")
        
        # Construct request for vision model
        vision_prompt = build_vision_prompt(prompt)
        
        # add hint
        if not test_mode:
            vision_result = fal_client.subscribe(
                DEFAULT_VISION_ENDPOINT,
                arguments={
                    "image_urls": [image_url],
                    "prompt": vision_prompt,
                    "model": DEFAULT_VISION_MODEL
                }
            )
            print(vision_result)
        
        # Extract the generated text
            generated_prompt = sanitize_generated_prompt(vision_result.get('output', '').strip())
            log.info(f"  --> Generated Prompt: \"{generated_prompt}\"")

        # Video Generation
        log.info(f"  [3/4] Generating video using {model_endpoint}...")

        result = None

        if not test_mode:
            duration = normalize_duration(duration)

        
            video_handler = fal_client.submit(
                model_endpoint,
                arguments={
                    "image_url": image_url,
                    "prompt": generated_prompt,
                    "duration": duration,
                    "resolution": "1080p",
                    "aspect_ratio": "9:16"
                }
            )
            result = video_handler.get()

            print (result)

        # Download
        if result != None:
            if 'video' in result and 'url' in result['video']:
                video_url = result['video']['url']
                log.info("  [4/4] Video generated successfully. Downloading...")
                download_video(video_url, output_path)

        elif test_mode:
            video_url = "https://v3b.fal.media/files/b/0a8866f6/dmGBclH_CBmaku8J31ZE8_output.mp4"
            log.info("defaulting...")
            download_video(video_url, output_path)

        else:
            log.error(f"  Error: No video URL returned. Result: {result}")

    except Exception as e:
        log.error(f"  Error processing {image_path}: {e}")

def mass_generation(
    image_dict, 
    duration = 5,
    output_dir = "generated_videos",
    model_endpoint = DEFAULT_VIDEO_ENDPOINT, 
    test_mode = False):
    """
    1. Uploads local images to Fal.
    2. Uses a Vision model to generate a custom cinematic prompt.
    3. Sends the image + generated prompt to the Video generation API.
    4. Downloads the result.

    Args:
        image_dict (dict): { "path/to/image.jpg": "Optional hint (or None)" }
        model_endpoint (str): The video generation model endpoint.
        duration (str): Duration (e.g., "5s"). Different models have different options, so check documentation.
        output_dir (str): Folder to save downloaded videos.
    """
    
    if not os.environ.get("FAL_KEY"):
        log.critical("Error: FAL_KEY not found. Check .env")
        return

    total = len(image_dict)
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    
    for i, (image_path, user_hint) in enumerate(image_dict.items(), 1):
        base_name = os.path.splitext(os.path.basename(image_path))[0]
        output_path = os.path.join(output_dir, f"{base_name}_video.mp4")
        log.info(f"Generating {i}/{total}: {output_path}")
        generate_video_single(
            image_path=image_path,
            duration=duration,
            output_path=output_path,
            prompt=user_hint,
            model_endpoint=model_endpoint,
            test_mode=test_mode
        )
        
    return 


def download_video(url, output_path):
    """Downloads video directly to a specific file path."""
    try:
        response = requests.get(url, stream=True, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        
        with open(output_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        print(f"  Saved to: {output_path}")
    except Exception as e:
        print(f"  Failed to download: {e}")



if __name__ == "__main__":

    image_file_1 = "testing_tools/input_videos/davide.jpg"
    image_file_2 = "testing_tools/input_videos/retrospettiva.jpg"
    image_file_3 = "testing_tools/input_videos/testaccio.jpg"
    image_dict = {image_file_1:None, image_file_2: None, image_file_3: None}

    mass_generation(image_dict)
