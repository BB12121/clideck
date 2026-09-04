import base64
import json
import os
import re
import subprocess
import ffmpeg
from PIL import Image, ImageDraw, ImageFont

from app.utils.logger import get_logger
from app.utils.path_helper import get_app_dir

logger = get_logger(__name__)
class VideoReader:
    def __init__(self,
                 video_path: str,
                 grid_size=(3, 3),
                 frame_interval=2,
                 unit_width=960,
                 unit_height=540,
                 save_quality=90,
                 font_path="fonts/arial.ttf",
                 frame_dir=None,
                 grid_dir=None):
        self.video_path = video_path
        self.grid_size = grid_size
        self.frame_interval = frame_interval
        self.unit_width = unit_width
        self.unit_height = unit_height
        self.save_quality = save_quality
        self.frame_dir = frame_dir or get_app_dir("output_frames")
        self.grid_dir = grid_dir or get_app_dir("grid_output")
        print(f"视频路径：{video_path}",self.frame_dir,self.grid_dir)
        self.font_path = font_path

    def format_time(self, seconds: float) -> str:
        mm = int(seconds // 60)
        ss = int(seconds % 60)
        return f"{mm:02d}_{ss:02d}"

    def extract_time_from_filename(self, filename: str) -> float:
        match = re.search(r"frame_(\d{2})_(\d{2})\.jpg", filename)
        if match:
            mm, ss = map(int, match.groups())
            return mm * 60 + ss
        return float('inf')

    def extract_frames(self, max_frames=1000) -> list[str]:

        try:
            os.makedirs(self.frame_dir, exist_ok=True)
            duration = float(ffmpeg.probe(self.video_path)["format"]["duration"])
            timestamps = list(range(0, int(duration), self.frame_interval))
            if len(timestamps) > max_frames:
                # Keep coverage across the whole video instead of taking only
                # the first N frames when a long video exceeds the cap.
                if max_frames <= 1:
                    timestamps = [timestamps[len(timestamps) // 2]]
                else:
                    indexes = [round(i * (len(timestamps) - 1) / (max_frames - 1)) for i in range(max_frames)]
                    timestamps = [timestamps[index] for index in indexes]

            image_paths = []
            for ts in timestamps:
                time_label = self.format_time(ts)
                output_path = os.path.join(self.frame_dir, f"frame_{time_label}.jpg")
                # Reuse frames cached for this concrete video's vision profile.
                if os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
                    image_paths.append(output_path)
                    continue
                cmd = ["ffmpeg", "-ss", str(ts), "-i", self.video_path, "-frames:v", "1", "-q:v", "2", "-y", output_path,
                       "-hide_banner", "-loglevel", "error"]
                subprocess.run(cmd, check=True)
                image_paths.append(output_path)
            return image_paths
        except Exception as e:
            logger.error(f"分割帧发生错误：{str(e)}")
            raise ValueError("视频处理失败")

    def group_images(self) -> list[list[str]]:
        image_files = [os.path.join(self.frame_dir, f) for f in os.listdir(self.frame_dir) if
                       f.startswith("frame_") and f.endswith(".jpg")]
        image_files.sort(key=lambda f: self.extract_time_from_filename(os.path.basename(f)))
        group_size = self.grid_size[0] * self.grid_size[1]
        return [image_files[i:i + group_size] for i in range(0, len(image_files), group_size)]

    def concat_images(self, image_paths: list[str], name: str) -> str:
        os.makedirs(self.grid_dir, exist_ok=True)
        font = ImageFont.truetype(self.font_path, 48) if os.path.exists(self.font_path) else ImageFont.load_default()
        images = []

        for path in image_paths:
            img = Image.open(path).convert("RGB").resize((self.unit_width, self.unit_height), Image.Resampling.LANCZOS)
            timestamp = re.search(r"frame_(\d{2})_(\d{2})\.jpg", os.path.basename(path))
            time_text = f"{timestamp.group(1)}:{timestamp.group(2)}" if timestamp else ""
            draw = ImageDraw.Draw(img)
            draw.text((10, 10), time_text, fill="yellow", font=font, stroke_width=1, stroke_fill="black")
            images.append(img)

        cols, rows = self.grid_size
        grid_img = Image.new("RGB", (self.unit_width * cols, self.unit_height * rows), (255, 255, 255))

        for i, img in enumerate(images):
            x = (i % cols) * self.unit_width
            y = (i // cols) * self.unit_height
            grid_img.paste(img, (x, y))

        save_path = os.path.join(self.grid_dir, f"{name}.jpg")
        grid_img.save(save_path, quality=self.save_quality)
        return save_path

    def encode_images_to_base64(self, image_paths: list[str]) -> list[str]:
        base64_images = []
        for path in image_paths:
            with open(path, "rb") as img_file:
                encoded_string = base64.b64encode(img_file.read()).decode("utf-8")
                base64_images.append(f"data:image/jpeg;base64,{encoded_string}")
        return base64_images

    def _cached_grid_paths(self) -> list[str] | None:
        manifest_path = os.path.join(self.grid_dir, "manifest.json")
        try:
            with open(manifest_path, "r", encoding="utf-8") as manifest_file:
                manifest = json.load(manifest_file)
            names = manifest.get("files", [])
            if not isinstance(names, list) or not names:
                return None
            paths = [os.path.join(self.grid_dir, str(name)) for name in names]
            if all(os.path.isfile(path) and os.path.getsize(path) > 0 for path in paths):
                return paths
        except (OSError, ValueError, TypeError):
            return None
        return None

    def _cleanup_intermediate_frames(self) -> None:
        for file in os.listdir(self.frame_dir):
            if file.startswith("frame_") and file.endswith(".jpg"):
                try:
                    os.remove(os.path.join(self.frame_dir, file))
                except OSError:
                    logger.warning("无法清理中间帧: %s", file)

    def run(self, max_grids: int | None = None)->list[str]:
        logger.info("开始提取视频帧...")
        try:
            # 确保目录存在
            print(self.frame_dir,self.grid_dir)
            os.makedirs(self.frame_dir, exist_ok=True)
            os.makedirs(self.grid_dir, exist_ok=True)
            #清空帧文件夹
            # Keep cached frames; extraction below skips files already present.
            #清空网格文件夹
            cached_paths = self._cached_grid_paths()
            if cached_paths:
                logger.info("检测到视频视觉缓存，跳过抽帧和拼图")
                return self.encode_images_to_base64(cached_paths)
            max_frames = 1000
            if max_grids is not None:
                max_grids = max(1, int(max_grids))
                max_frames = max_grids * self.grid_size[0] * self.grid_size[1]
            self.extract_frames(max_frames=max_frames)
            print("2#3",self.frame_dir,self.grid_dir)
            logger.info("开始拼接网格图...")
            image_paths = []
            groups = self.group_images()
            if max_grids is not None and len(groups) > max_grids:
                # Select representative groups over the complete timeline.
                if max_grids == 1:
                    groups = [groups[len(groups) // 2]]
                else:
                    indexes = [round(i * (len(groups) - 1) / (max_grids - 1)) for i in range(max_grids)]
                    groups = [groups[index] for index in indexes]
                logger.info(f"视频较长，仅保留 {len(groups)} 组均匀分布的视觉上下文")
            for idx, group in enumerate(groups, start=1):
                if len(group) < self.grid_size[0] * self.grid_size[1]:
                    logger.warning(f"⚠️ 跳过第 {idx} 组，图片不足 {self.grid_size[0] * self.grid_size[1]} 张")
                    continue
                out_path = os.path.join(self.grid_dir, f"grid_{idx}.jpg")
                if not (os.path.isfile(out_path) and os.path.getsize(out_path) > 0):
                    out_path = self.concat_images(group, f"grid_{idx}")
                image_paths.append(out_path)

            logger.info("📤 开始编码图像...")
            if not image_paths:
                raise ValueError("未生成可用的视觉拼图")
            manifest_path = os.path.join(self.grid_dir, "manifest.json")
            temp_manifest = f"{manifest_path}.tmp"
            with open(temp_manifest, "w", encoding="utf-8") as manifest_file:
                json.dump(
                    {
                        "version": 1,
                        "grid_size": list(self.grid_size),
                        "frame_interval": self.frame_interval,
                        "max_grids": max_grids,
                        "files": [os.path.basename(path) for path in image_paths],
                    },
                    manifest_file,
                    ensure_ascii=False,
                    indent=2,
                )
            os.replace(temp_manifest, manifest_path)
            urls = self.encode_images_to_base64(image_paths)
            # Raw frames are only an intermediate for building reusable grids.
            self._cleanup_intermediate_frames()
            return urls
        except Exception as e:
            logger.error(f"发生错误：{str(e)}")
            raise ValueError("视频处理失败")


