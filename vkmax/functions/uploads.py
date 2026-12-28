import asyncio
import re
from io import BufferedIOBase
from typing import Any

import aiohttp

from vkmax.raw_client import MaxClient as RawClient


class UploadMethods(RawClient):
    async def download_video(
        self,
        chat_id: int,
        message_id: str | int,
        video_id: int,
    ) -> str:
        """Requests a direct link to download the video.

        The "cache" and "EXTERNAL" entries are ignored. Among the remaining
        formats the highest resolution wins: keys ending in a number (e.g.
        MP4_1080) are compared by that number, ties are broken by key name.
        Keys without a numeric suffix are only used if no numbered format
        exists (then the lexicographically greatest key wins).
        """

        resp = await self.invoke_method(
            opcode=83,
            payload={
                "videoId": video_id,
                "chatId": chat_id,
                "messageId": int(message_id),
            },
        )

        if not resp:
            raise ValueError("Video not found")

        formats = resp["payload"]
        formats.pop("cache", None)
        formats.pop("EXTERNAL", None)
        if not formats:
            raise ValueError("Video has no downloadable formats")

        def quality(key: str) -> tuple[int, str]:
            match = re.search(r"(\d+)$", key)
            return (int(match.group(1)) if match else -1, key)

        return formats[max(formats, key=quality)]

    async def download_file(
        self,
        chat_id: int,
        message_id: str | int,
        file_id: int,
    ) -> str:
        """Requests a direct link to download the file"""

        resp = await self.invoke_method(
            opcode=88,
            payload={
                "fileId": file_id,
                "chatId": chat_id,
                "messageId": int(message_id),
            },
        )
        if not resp:
            raise ValueError("File not found")
        return resp["payload"]["url"]

    async def upload_photo(
        self,
        chat_id: int,
        stream: BufferedIOBase,
    ) -> dict[str, Any]:
        """Uploads one photo from the provided I/O stream

        Returns an attachment object to use in vkmax.functions.messages
        as a list item in `attaches` argument"""

        resp = await self.invoke_method(
            opcode=80,
            payload={"count": 1},
        )

        if not resp:
            raise ValueError("Photo not found")

        upload_url = resp["payload"]["url"]

        resp = await self._upload(
            chat_id,
            upload_url,
            stream,
            attach_type="PHOTO",
            filename="image.jpg",
            mimetype="image/jpeg",
        )
        token = list(resp["photos"].values())[0]["token"]

        return {
            "_type": "PHOTO",
            "photoToken": token,
        }

    async def upload_video(
        self,
        chat_id: int,
        stream: BufferedIOBase,
    ) -> dict[str, Any]:
        """Uploads one video from the provided I/O stream

        Returns an attachment object to use in vkmax.functions.messages
        as a list item in `attaches` argument"""

        resp = await self.invoke_method(
            opcode=82,
            payload={
                "count": 1,
            },
        )

        if not resp:
            raise ValueError("Failed to upload video")

        info = resp["payload"]["info"][0]

        upload_url = info["url"]
        video_id = info["videoId"]
        token = info["token"]

        del info, resp

        await self._upload(
            chat_id,
            upload_url,
            stream,
            attach_type="VIDEO",
            filename="video.mp4",
            mimetype="video/mp4",
        )

        future = asyncio.get_running_loop().create_future()
        self._video_pending[video_id] = future
        await future

        return {
            "_type": "VIDEO",
            "videoId": video_id,
            "token": token,
        }

    async def upload_file(
        self,
        chat_id: int,
        stream: BufferedIOBase,
        filename: str = "file.bin",
    ) -> dict[str, Any]:
        """Uploads one file from the provided I/O stream

        Returns an attachment object to use in vkmax.functions.messages
        as a list item in `attaches` argument"""

        resp = await self.invoke_method(
            opcode=87,
            payload={
                "count": 1,
            },
        )

        if not resp:
            raise ValueError("Failed to upload file")
        info = resp["payload"]["info"][0]

        upload_url = info["url"]
        file_id = info["fileId"]

        del info, resp

        await self._upload(
            chat_id,
            upload_url,
            stream,
            attach_type="FILE",
            filename=filename,
            mimetype="application/octet-stream",
        )

        future = asyncio.get_running_loop().create_future()
        self._file_pending[file_id] = future
        await future

        return {
            "_type": "FILE",
            "fileId": file_id,
        }

    async def _upload(
        self,
        chat_id: int,
        url: str,
        stream: BufferedIOBase,
        attach_type: str,
        filename: str,
        mimetype: str,
    ) -> dict[str, Any]:
        """Posts the stream and returns the parsed JSON response.

        The stream belongs to the caller: it is read here but never closed.
        """

        await self.invoke_method(
            opcode=65,
            payload={
                "chatId": chat_id,
                "type": attach_type,
            },
        )

        headers = {
            "Accept": "*/*",
            "Accept-Language": "ru-RU,ru;q=0.9",
            "Origin": "https://web.max.ru",
            "Referer": "https://web.max.ru/",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "cross-site",
            "User-Agent": self.user_agent["headerUserAgent"],
        }

        if not self._http_pool:
            self._http_pool = aiohttp.ClientSession()

        data = aiohttp.FormData()
        data.add_field(
            "file",
            stream,
            filename=filename,
            content_type=mimetype,
        )

        async with self._http_pool.post(
            url,
            headers=headers,
            data=data,
        ) as resp:
            resp.raise_for_status()
            return await resp.json(content_type=None)
