"""Arbitrage de la VRAM : les appels LLM peuvent se chevaucher, la génération d'image est exclusive.

Avec 12 Go, un 14B (~10 Go avec son contexte) et SDXL (~7 Go) ne tiennent pas ensemble :
l'image attend la fin des appels LLM en cours, bloque les nouveaux, puis l'Illustrator
décharge Ollama avant d'appeler ComfyUI.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class GpuArbiter:
    def __init__(self) -> None:
        self._cond = asyncio.Condition()
        self._llm_users = 0
        self._image_active = False
        self._image_waiting = 0

    @property
    def busy(self) -> dict:
        return {"llm": self._llm_users, "image": self._image_active, "image_waiting": self._image_waiting}

    @asynccontextmanager
    async def llm(self) -> AsyncIterator[None]:
        async with self._cond:
            await self._cond.wait_for(lambda: not self._image_active and self._image_waiting == 0)
            self._llm_users += 1
        try:
            yield
        finally:
            async with self._cond:
                self._llm_users -= 1
                self._cond.notify_all()

    @asynccontextmanager
    async def image(self) -> AsyncIterator[None]:
        async with self._cond:
            self._image_waiting += 1
            try:
                await self._cond.wait_for(lambda: not self._image_active and self._llm_users == 0)
            finally:
                self._image_waiting -= 1
                self._cond.notify_all()
            self._image_active = True
        try:
            yield
        finally:
            async with self._cond:
                self._image_active = False
                self._cond.notify_all()
