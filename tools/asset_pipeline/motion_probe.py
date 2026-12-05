"""在本机提取原片短镜头的人体骨架并导出待复核证据。"""

import argparse
import hashlib
import json
import math
import time
from itertools import groupby
from pathlib import Path

JOINTS = (
    "nose", "left_eye_inner", "left_eye", "left_eye_outer", "right_eye_inner",
    "right_eye", "right_eye_outer", "left_ear", "right_ear", "mouth_left",
    "mouth_right", "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_pinky", "right_pinky", "left_index",
    "right_index", "left_thumb", "right_thumb", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle", "left_heel",
    "right_heel", "left_foot_index", "right_foot_index",
)
GROUPS = {
    "torso": (11, 12, 23, 24),
    "arms": (11, 12, 13, 14, 15, 16),
    "hands": (15, 16, 17, 18, 19, 20, 21, 22),
    "legs": (23, 24, 25, 26, 27, 28),
    "feet": (27, 28, 29, 30, 31, 32),
    "full_body": (11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32),
}
CONNECTIONS = (
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21), (12, 14),
    (14, 16), (16, 18), (16, 20), (16, 22), (11, 23), (12, 24), (23, 24),
    (23, 25), (25, 27), (27, 29), (29, 31), (24, 26), (26, 28), (28, 30), (30, 32),
)
CONFIDENCE = 0.5


def inside_image(point):
    return 0 <= point["x"] < 1 and 0 <= point["y"] < 1


def point_usable(point, threshold):
    visibility = point["visibility"]
    presence = point["presence"]
    return (
        inside_image(point)
        and point.get("inside_input", True)
        and visibility is not None
        and presence is not None
        and visibility >= threshold
        and presence >= threshold
    )


def summarize_landmarks(poses, threshold):
    usable = [[point_usable(point, threshold) for point in pose] for pose in poses]
    groups = {}
    for name, indices in GROUPS.items():
        good = [bool(frame) and all(frame[index] for index in indices) for frame in usable]
        longest_gap = max(
            (sum(1 for _ in frames) for valid, frames in groupby(good) if not valid),
            default=0,
        )
        groups[name] = {
            "usable_frames": sum(good),
            "longest_unusable_run_frames": longest_gap,
        }
    return {
        "frame_count": len(poses),
        "detected_frames": sum(bool(pose) for pose in poses),
        "point_threshold": threshold,
        "groups": groups,
    }


def point_data(point):
    return {
        "x": point.x,
        "y": point.y,
        "z": point.z,
        "visibility": point.visibility,
        "presence": point.presence,
    }


def to_clip_point(point, crop, clip_size):
    left, top, width, height = crop
    clip_width, clip_height = clip_size
    data = point_data(point)
    data["inside_input"] = inside_image(data)
    data["x"] = (left + width * point.x) / clip_width
    data["y"] = (top + height * point.y) / clip_height
    data["z"] = width * point.z / clip_width
    return data


def draw_pose(cv, original, pose, fraction):
    annotated = original.copy()
    height, width = annotated.shape[:2]
    drawable = [inside_image(point) for point in pose]
    usable = [point_usable(point, CONFIDENCE) for point in pose]
    pixels = [(int(p["x"] * width), int(p["y"] * height)) for p in pose]
    for start, end in CONNECTIONS:
        if pose and drawable[start] and drawable[end]:
            color = (54, 235, 40) if usable[start] and usable[end] else (20, 165, 255)
            cv.line(annotated, pixels[start], pixels[end], color, 3, cv.LINE_AA)
    for index in range(11, len(pose)):
        if drawable[index]:
            color = (54, 235, 40) if usable[index] else (20, 165, 255)
            cv.circle(annotated, pixels[index], 5, color, -1, cv.LINE_AA)
    preview_size = (int(width * fraction), int(height * fraction))
    return cv.hconcat([
        cv.resize(original, preview_size, interpolation=cv.INTER_AREA),
        cv.resize(annotated, preview_size, interpolation=cv.INTER_AREA),
    ])


def run_probe(args):
    import cv2 as cv
    import mediapipe as mp

    clock_start = time.perf_counter()
    cv.setNumThreads(2)
    video = cv.VideoCapture(str(args.clip))
    if not video.isOpened():
        raise ValueError(f"无法读取短片 {args.clip}")
    writer = None
    try:
        fps = video.get(cv.CAP_PROP_FPS)
        width = int(video.get(cv.CAP_PROP_FRAME_WIDTH))
        height = int(video.get(cv.CAP_PROP_FRAME_HEIGHT))
        if not math.isfinite(fps) or fps <= 0 or width <= 0 or height <= 0:
            raise ValueError(f"无法读取短片的帧率或分辨率 {args.clip}")
        crop = args.crop or (0, 0, width, height)
        left, top, crop_width, crop_height = crop
        if (
            min(left, top) < 0
            or min(crop_width, crop_height) <= 0
            or left + crop_width > width
            or top + crop_height > height
        ):
            raise ValueError(f"裁切范围超出短片 {width} × {height}")
        args.output.mkdir(parents=True, exist_ok=True)
        fraction = min(1, 800 / width)
        preview_size = (2 * int(width * fraction), int(height * fraction))
        writer = cv.VideoWriter(
            str(args.output / "comparison.mp4"),
            cv.VideoWriter_fourcc(*"mp4v"),
            fps,
            preview_size,
        )
        if not writer.isOpened():
            raise ValueError("无法创建对照视频")

        vision = mp.tasks.vision
        result_frames = []
        inference_seconds = 0.0
        options = vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(args.model)),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=CONFIDENCE,
            min_pose_presence_confidence=CONFIDENCE,
            min_tracking_confidence=CONFIDENCE,
        )
        with vision.PoseLandmarker.create_from_options(options) as landmarker:
            while True:
                success, frame = video.read()
                if not success:
                    break
                frame_number = len(result_frames)
                seconds = frame_number / fps
                crop_bgr = frame[top:top + crop_height, left:left + crop_width]
                crop_rgb = cv.cvtColor(crop_bgr, cv.COLOR_BGR2RGB)
                model_input = mp.Image(image_format=mp.ImageFormat.SRGB, data=crop_rgb)
                start_inference = time.perf_counter()
                result = landmarker.detect_for_video(model_input, round(seconds * 1000))
                inference_seconds += time.perf_counter() - start_inference
                pose = [
                    to_clip_point(point, crop, (width, height))
                    for point in next(iter(result.pose_landmarks), [])
                ]
                world_pose = [
                    point_data(point) for point in next(iter(result.pose_world_landmarks), [])
                ]
                result_frames.append({
                    "frame": frame_number,
                    "clip_seconds": round(seconds, 6),
                    "source_seconds": round(args.source_seconds + seconds, 6),
                    "image_landmarks": pose,
                    "world_landmarks": world_pose,
                })
                writer.write(draw_pose(cv, frame, pose, fraction))
    finally:
        video.release()
        if writer is not None:
            writer.release()

    if not result_frames:
        raise ValueError(f"短片没有读出任何画面 {args.clip}")
    with args.model.open("rb") as model_file:
        model_digest = hashlib.file_digest(model_file, "sha256").hexdigest()
    report = {
        "source_file": args.source_file,
        "source_start_seconds": args.source_seconds,
        "source_end_seconds_exclusive": round(args.source_seconds + len(result_frames) / fps, 6),
        "clip": str(args.clip),
        "fps": fps,
        "clip_size": [width, height],
        "model_input_crop_xywh": list(crop),
        "mediapipe_version": mp.__version__,
        "model": args.model.name,
        "model_sha256": model_digest,
        "joint_order": JOINTS,
        "metrics": summarize_landmarks(
            [frame["image_landmarks"] for frame in result_frames], CONFIDENCE,
        ),
        "timing_seconds": {
            "inference": round(inference_seconds, 3),
            "decode_inference_comparison": round(time.perf_counter() - clock_start, 3),
            "manual_cleanup": None,
        },
        "frames": result_frames,
    }
    (args.output / "pose.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps({key: report[key] for key in (
        "source_file", "metrics", "timing_seconds",
    )}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path, help="固定帧率、截取自原片的短视频")
    parser.add_argument("model", type=Path, help="MediaPipe Pose Landmarker 模型文件")
    parser.add_argument("output", type=Path, help="骨架 JSON 和原片并排对照视频的输出目录")
    parser.add_argument("--source-file", required=True, help="原片文件名")
    parser.add_argument("--source-seconds", required=True, type=float, help="截片起点在原片的秒数")
    parser.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"),
                        help="模型输入区域在截片的像素坐标")
    args = parser.parse_args()
    if not math.isfinite(args.source_seconds) or args.source_seconds < 0:
        parser.error("原片起点必须是非负有限秒数")
    try:
        run_probe(args)
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
