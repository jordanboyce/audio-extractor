from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import structlog
import os
from pathlib import Path
import asyncio

from .models import ExtractRequest, ExtractResponse, InfoResponse, AudioFormat
from .utils import AudioExtractor

# Configure structured logging
structlog.configure(
    processors=[
        structlog.stdlib.filter_by_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer()
    ],
    context_class=dict,
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=True,
)

logger = structlog.get_logger()

app = FastAPI(
    title="YouTube Audio Extractor API",
    description="Extract audio from YouTube videos using yt-dlp",
    version="1.0.0"
)

# Initialize extractor
DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "/app/downloads")
extractor = AudioExtractor(DOWNLOAD_DIR)

# CORS configuration
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "").split(",")
ALLOWED_ORIGINS = [origin.strip() for origin in ALLOWED_ORIGINS if origin.strip()]
DEBUG_MODE = os.getenv("DEBUG_MODE", "false").lower() == "true"

# Mount static files for serving downloads
download_path = Path(DOWNLOAD_DIR)
download_path.mkdir(exist_ok=True)
app.mount("/files", StaticFiles(directory=str(download_path)), name="files")

# Configure CORS middleware
if DEBUG_MODE:
    # In debug mode, allow all origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    logger.info("CORS configured for DEBUG MODE - allowing all origins")
elif ALLOWED_ORIGINS:
    # In production mode, only allow specific origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    logger.info("CORS configured for PRODUCTION MODE", allowed_origins=ALLOWED_ORIGINS)
else:
    # No CORS if no origins specified and not in debug mode
    logger.warning("No CORS configuration - API will only accept same-origin requests")

# Background cleanup task
async def periodic_cleanup():
    while True:
        try:
            extractor.cleanup_old_files(max_age_hours=24)
            await asyncio.sleep(3600)  # Run every hour
        except Exception as e:
            logger.error("Cleanup task failed", error=str(e))
            await asyncio.sleep(300)  # Retry in 5 minutes

@app.on_event("startup")
async def startup_event():
    """Start background tasks"""
    asyncio.create_task(periodic_cleanup())
    logger.info("YouTube Audio Extractor API started")

@app.get("/")
async def root():
    return {
        "message": "YouTube Audio Extractor API",
        "version": "1.0.0",
        "endpoints": {
            "extract": "/extract",
            "info": "/info",
            "download": "/download/{filename}",
            "health": "/health"
        }
    }

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "download_dir": DOWNLOAD_DIR,
        "download_dir_exists": download_path.exists()
    }

@app.post("/info", response_model=InfoResponse)
async def get_video_info(request: dict):
    """Get video information without downloading"""
    url = request.get("url")
    if not url:
        raise HTTPException(status_code=400, detail="URL is required")
    
    try:
        result = await extractor.get_video_info(url)
        
        if result['success']:
            return InfoResponse(
                success=True,
                message="Video info retrieved successfully",
                info=result['info']
            )
        else:
            return InfoResponse(
                success=False,
                message=f"Failed to get video info: {result.get('error', 'Unknown error')}"
            )
            
    except Exception as e:
        logger.error("Info endpoint failed", url=url, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/extract")
async def extract_audio(request: ExtractRequest, background_tasks: BackgroundTasks):
    """Extract audio from YouTube video and return file directly"""
    try:
        result = await extractor.extract_audio(
            url=str(request.url),
            format=request.format.value,
            quality=request.quality.value,
            output_filename=request.output_filename
        )

        if result['success']:
            file_path = Path(DOWNLOAD_DIR) / result['filename']

            # Schedule cleanup for this specific file after some time
            background_tasks.add_task(
                cleanup_file_after_delay,
                result['filename'],
                delay_hours=2
            )

            # Return the file directly
            return FileResponse(
                path=str(file_path),
                filename=result['filename'],
                media_type='audio/mpeg' if request.format == AudioFormat.mp3 else 'application/octet-stream',
                headers={
                    "X-Title": result.get('title', ''),
                    "X-Duration": str(result.get('duration', 0)),
                    "X-File-Size": str(result.get('file_size', 0))
                }
            )
        else:
            raise HTTPException(status_code=400, detail=f"Extraction failed: {result.get('error', 'Unknown error')}")

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Extract endpoint failed", url=str(request.url), error=str(e))
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/download/{filename}")
async def download_file(filename: str):
    """Download extracted audio file"""
    file_path = Path(DOWNLOAD_DIR) / filename
    
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    
    return FileResponse(
        path=str(file_path),
        filename=filename,
        media_type='application/octet-stream'
    )

@app.delete("/files/{filename}")
async def delete_file(filename: str):
    """Delete a specific file"""
    file_path = Path(DOWNLOAD_DIR) / filename
    
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    
    try:
        file_path.unlink()
        logger.info("File deleted", filename=filename)
        return {"success": True, "message": f"File {filename} deleted successfully"}
    except Exception as e:
        logger.error("File deletion failed", filename=filename, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))

async def cleanup_file_after_delay(filename: str, delay_hours: int = 2):
    """Delete a file after a specified delay"""
    await asyncio.sleep(delay_hours * 3600)
    try:
        file_path = Path(DOWNLOAD_DIR) / filename
        if file_path.exists():
            file_path.unlink()
            logger.info("File cleaned up after delay", filename=filename)
    except Exception as e:
        logger.error("Delayed cleanup failed", filename=filename, error=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)