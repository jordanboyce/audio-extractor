import os
import re
import asyncio
import yt_dlp
import structlog
from pathlib import Path
from typing import Optional, Dict, Any

logger = structlog.get_logger()

class AudioExtractor:
    def __init__(self, download_dir: str = "/app/downloads"):
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(exist_ok=True)
        
    def _sanitize_filename(self, filename: str) -> str:
        """Sanitize filename for filesystem compatibility"""
        filename = re.sub(r'[<>:"/\\|?*]', '_', filename)
        return filename[:200]
    
    def _get_base_ydl_opts(self) -> Dict[str, Any]:
        """Get base yt-dlp options to handle YouTube's restrictions"""
        return {
            'extract_flat': False,
            'writethumbnail': False,
            'writeinfojson': False,
            'writedescription': False,
            'writesubtitles': False,
            'writeautomaticsub': False,
            'ignoreerrors': False,
            'no_warnings': False,
            'extractaudio': True,
            'noplaylist': True,
            'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'retries': 3,
            'file_access_retries': 3,
            'fragment_retries': 3,
        }
    
    def _get_ydl_opts(self, format: str, quality: str, output_path: str) -> Dict[str, Any]:
        """Get yt-dlp options with postprocessing"""
        opts = self._get_base_ydl_opts()

        # Update with extraction specific options
        opts.update({
            'format': 'bestaudio[ext=m4a]/bestaudio/best',
            'outtmpl': str(output_path),
        })

        # Post-processing for audio extraction
        postprocessors = []

        audio_postprocessor = {
            'key': 'FFmpegExtractAudio',
            'preferredcodec': format,
        }

        if quality != 'best':
            audio_postprocessor['preferredquality'] = quality

        postprocessors.append(audio_postprocessor)
        opts['postprocessors'] = postprocessors

        return opts
    
    async def get_video_info(self, url: str) -> Dict[str, Any]:
        """Get video information without downloading"""
        try:
            ydl_opts = self._get_base_ydl_opts()
            ydl_opts.update({
                'quiet': True,
                'extract_flat': False,
            })
            
            def extract_info():
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    return ydl.extract_info(url, download=False)
            
            loop = asyncio.get_event_loop()
            info = await loop.run_in_executor(None, extract_info)
            
            if not info:
                return {'success': False, 'error': 'Could not extract video information'}
            
            return {
                'success': True,
                'info': {
                    'title': info.get('title', 'Unknown'),
                    'duration': info.get('duration', 0),
                    'uploader': info.get('uploader', 'Unknown'),
                    'view_count': info.get('view_count'),
                    'upload_date': info.get('upload_date'),
                    'formats': [
                        {
                            'format_id': f.get('format_id'),
                            'ext': f.get('ext'),
                            'quality': f.get('quality'),
                            'filesize': f.get('filesize'),
                            'acodec': f.get('acodec')
                        } 
                        for f in info.get('formats', [])
                        if f.get('acodec') and f.get('acodec') != 'none'
                    ][:5]
                }
            }
            
        except Exception as e:
            logger.error("Failed to extract video info", url=url, error=str(e))
            return {'success': False, 'error': str(e)}
    
    async def extract_audio_simple(self, url: str, format: str = "mp3", quality: str = "192",
                                   output_filename: Optional[str] = None) -> Dict[str, Any]:
        """Simple full audio extraction without trimming"""
        try:
            # Get video info first
            info_result = await self.get_video_info(url)
            if not info_result['success']:
                return info_result

            video_info = info_result['info']

            # Generate output filename
            if output_filename:
                base_filename = self._sanitize_filename(output_filename)
            else:
                base_filename = self._sanitize_filename(video_info['title'])

            # Direct download to final location
            final_path = self.download_dir / f"{base_filename}.{format}"
            output_template = str(final_path).replace(f'.{format}', '.%(ext)s')

            # Download and convert audio directly
            download_opts = self._get_ydl_opts(format, quality, output_template)

            logger.info("Downloading full audio", url=url, output_path=str(final_path))

            def download_full():
                with yt_dlp.YoutubeDL(download_opts) as ydl:
                    ydl.download([url])

            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, download_full)

            # Verify final file exists
            if final_path.exists():
                file_size = final_path.stat().st_size

                logger.info("Audio extraction completed",
                           filename=final_path.name,
                           size_mb=file_size / (1024*1024))

                return {
                    'success': True,
                    'filename': final_path.name,
                    'file_size': file_size,
                    'title': video_info['title'],
                    'duration': video_info['duration']
                }
            else:
                return {'success': False, 'error': 'Audio file was not created'}
                
        except Exception as e:
            logger.error("Audio extraction failed", url=url, error=str(e))
            return {'success': False, 'error': str(e)}
    
    async def extract_audio(self, url: str, format: str = "mp3", quality: str = "192",
                          output_filename: Optional[str] = None) -> Dict[str, Any]:
        """Extract full audio from YouTube video"""

        return await self.extract_audio_simple(url, format, quality, output_filename)
    
    def _time_to_seconds(self, time_str: str) -> float:
        """Convert time string (HH:MM:SS or MM:SS) to seconds"""
        try:
            parts = time_str.split(':')
            if len(parts) == 2:  # MM:SS
                return int(parts[0]) * 60 + int(parts[1])
            elif len(parts) == 3:  # HH:MM:SS
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            else:
                return float(parts[0])  # Just seconds
        except:
            return 0.0
    
    def cleanup_old_files(self, max_age_hours: int = 24):
        """Clean up files older than specified hours"""
        try:
            import time
            current_time = time.time()
            max_age_seconds = max_age_hours * 3600
            
            for file_path in self.download_dir.iterdir():
                if file_path.is_file() and not file_path.name.startswith('.'):
                    file_age = current_time - file_path.stat().st_mtime
                    if file_age > max_age_seconds:
                        file_path.unlink()
                        logger.info("Cleaned up old file", filename=file_path.name)
                        
        except Exception as e:
            logger.error("Cleanup failed", error=str(e))