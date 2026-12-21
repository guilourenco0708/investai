"""Alertas por Telegram (opcional). Nunca deixa uma falha de rede parar o bot."""
from __future__ import annotations

import logging
import threading

import requests

log = logging.getLogger("notify")


class Notifier:
    def __init__(self, token: str = "", chat_id: str = ""):
        self.token, self.chat_id = token, chat_id
        self.enabled = bool(token and chat_id)
        self.sync = False   # True no modo site: envia antes de o processo terminar

    def send(self, text: str) -> None:
        log.info("ALERTA: %s", text.replace("\n", " | "))
        if self.enabled and self.sync:
            self._post(text)
        elif self.enabled:
            threading.Thread(target=self._post, args=(text,), daemon=True).start()

    def _post(self, text: str) -> None:
        try:
            requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                          json={"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": True},
                          timeout=10)
        except requests.RequestException as e:
            log.warning("Falha ao enviar Telegram: %s", e)
