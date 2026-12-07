import logging
import urllib.parse

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
import httpx
from starlette.background import BackgroundTask

from windchimes.common.utils.user_agent import WINDOWS_CHROME_USER_AGENT
from windchimes.core.config import app_config


audio_proxy_router = APIRouter(prefix="/audio")


logger = logging.getLogger(__name__)


@audio_proxy_router.get("/")
async def fetch_audio_as_proxy(url: str, request: Request):
    """
    Route that acts like a proxy for bypassing CORS when fetching audio files

    Supports only Youtube HLS resources: m3u8 and seg.ts files

    If m3u8 file is passed in `url` param, it fetches it and replaces original segments
    (seg.ts) urls with proxied ones -
    https://youtube.com/seg.ts ->
    https://api.windchimes.com/youtube-hls-audio?url=https%3A//youtube.com/seg.ts
    (pseudo-example)

    If segment (seg.ts) file is passed, it just fetches it and streams it back
    """

    parsed_url = urllib.parse.urlparse(url)

    if parsed_url.hostname is None or not parsed_url.hostname.endswith(
        "googlevideo.com"
    ):
        raise HTTPException(
            status_code=400,
            detail="Url must point to Youtube CDN (googlevideo.com)",
        )

    client: httpx.AsyncClient | None = None
    response: httpx.Response | None = None

    try:
        client = httpx.AsyncClient(proxy=app_config.proxy.url)

        audio_request_headers = {
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Cache-Control": "no-cache",
            "Origin": "https://www.youtube.com",
            "Pragma": "no-cache",
            "Priority": "u=1, i",
            "Referer": "https://www.youtube.com/",
            "User-Agent": WINDOWS_CHROME_USER_AGENT,
        }
        if "Range" in request.headers:
            audio_request_headers["Range"] = request.headers["Range"]

        logger.info("Fetching HLS resource: %s. Proxy: %s", url, app_config.proxy.url)

        response = await client.send(
            request=client.build_request(
                url=url, method="GET", headers=audio_request_headers
            ),
            follow_redirects=True,
            stream=True,
        )

        if response.is_error:
            raise HTTPException(
                status_code=response.status_code,
                detail=f"Youtube CDN returned an error: {response.text}",
            )

        content_type = response.headers.get("Content-Type")

        logger.info(
            "Fetched HLS resource, content type: %s with code %s",
            content_type,
            response.status_code,
        )

        if "application/vnd.apple.mpegurl" in content_type:
            await response.aread()

            m3u8_data_with_proxied_urls = "\n".join(
                [
                    (
                        str(request.url.include_query_params(url=m3u8_line))
                        if not m3u8_line.startswith("#")
                        else m3u8_line
                    )
                    for m3u8_line in response.text.splitlines()
                ]
            )

            return Response(
                content=m3u8_data_with_proxied_urls,
                media_type="application/vnd.apple.mpegurl",
            )
        elif "application/octet-stream" in content_type or "audio/webm" in content_type:
            audio_response_headers = {
                header: response.headers[header]
                for header in response.headers.keys()
                if header
                in [
                    "Connection",
                    "Accept-Ranges",
                    "Content-Length",
                    "Cache-Control",
                    "Expires",
                    "Last-Modified",
                    "Vary",
                    "Content-Range",
                ]
            }

            logger.info('Headers: %s', audio_response_headers)

            return StreamingResponse(
                response.aiter_bytes(),
                media_type=content_type,
                headers=audio_response_headers,
                status_code=response.status_code,
                background=BackgroundTask(response.aclose),
            )
        else:
            raise HTTPException(
                status_code=500, detail=f"Unexpected content type: {content_type}"
            )
    except Exception as error:
        if response:
            await response.aclose()

        if client:
            await client.aclose()

        raise error
