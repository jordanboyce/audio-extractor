from pydantic import BaseModel, HttpUrl
from typing import Optional, List
from enum import Enum

class AudioFormat(str, Enum):
    mp3 = "mp3"
    m4a = "m4a"
    wav = "wav"
    flac = "flac"

class AudioQuality(str, Enum):
    best = "best"
    worst = "worst"
    high = "320"
    medium = "192" 
    low = "128"

class ExtractRequest(BaseModel):
    url: HttpUrl
    format: AudioFormat = AudioFormat.mp3
    quality: AudioQuality = AudioQuality.medium
    output_filename: Optional[str] = None

class ExtractResponse(BaseModel):
    success: bool
    message: str
    filename: Optional[str] = None
    download_url: Optional[str] = None
    duration: Optional[float] = None
    title: Optional[str] = None
    file_size: Optional[int] = None

class VideoInfo(BaseModel):
    title: str
    duration: float
    uploader: str
    view_count: Optional[int]
    upload_date: Optional[str]
    formats: List[dict]

class InfoResponse(BaseModel):
    success: bool
    message: str
    info: Optional[VideoInfo] = None