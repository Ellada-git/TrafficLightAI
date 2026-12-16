from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import torch
from torch import nn

FORMAT_VERSION = 1
DEFAULT_HIDDEN: tuple[int, ...] = (128, 128)

class ModelLoadError(ValueError):
    """Файл весов не читается или не соответствует ожидаемой модели."""

class QNetwork(nn.Module):
    def __init__(
        self,
        state_dim: int,
        action_dim: int,
        hidden: Sequence[int] = DEFAULT_HIDDEN,
    ) -> None:
        super().__init__()
        if state_dim <= 0 or action_dim <= 0:
            raise ValueError("Размерности состояния и действий должны быть положительными")
        widths = tuple(int(width) for width in hidden)
        if any(width <= 0 for width in widths):
            raise ValueError("Ширина скрытых слоёв должна быть положительной")

        self.state_dim = int(state_dim)
        self.action_dim = int(action_dim)
        self.hidden = widths

        layers: list[nn.Module] = []
        previous = self.state_dim
        for width in widths:
            layers.append(nn.Linear(previous, width))
            layers.append(nn.ReLU())
            previous = width
        layers.append(nn.Linear(previous, self.action_dim))
        self.net = nn.Sequential(*layers)

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return self.net(features)

class TorchQValueModel:
    def __init__(
        self,
        network: QNetwork,
        device: str | torch.device = "cpu",
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self._device = torch.device(device)
        self._network = network.to(self._device)
        self._network.eval()
        self.state_dim = network.state_dim
        self.action_dim = network.action_dim
        self.metadata: dict[str, Any] = dict(metadata or {})

    @property
    def network(self) -> QNetwork:
        return self._network

    def q_values(self, features: Sequence[float]) -> list[float]:
        if len(features) != self.state_dim:
            raise ValueError(
                f"Ожидается {self.state_dim} признаков, получено {len(features)}"
            )
        with torch.inference_mode():
            tensor = torch.as_tensor(
                list(features), dtype=torch.float32, device=self._device
            ).unsqueeze(0)
            output = self._network(tensor)
        return output.squeeze(0).tolist()

def save_model(
    network: QNetwork,
    path: str | Path,
    metadata: Mapping[str, Any] | None = None,
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "format_version": FORMAT_VERSION,
        "state_dim": network.state_dim,
        "action_dim": network.action_dim,
        "hidden": list(network.hidden),
        "state_dict": {
            name: tensor.detach().cpu() for name, tensor in network.state_dict().items()
        },
        "metadata": dict(metadata or {}),
    }
    torch.save(payload, target)
    return target

def load_model(
    path: str | Path,
    *,
    expected_state_dim: int | None = None,
    expected_action_dim: int | None = None,
    device: str | torch.device = "cpu",
) -> TorchQValueModel:
    source = Path(path)
    try:
        payload = torch.load(source, map_location="cpu", weights_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ModelLoadError(f"Не удалось прочитать файл весов {source}: {exc}") from exc

    if not isinstance(payload, dict):
        raise ModelLoadError("Файл весов имеет неожиданный формат")
    missing = {"format_version", "state_dim", "action_dim", "hidden", "state_dict"} - set(
        payload
    )
    if missing:
        raise ModelLoadError(
            "В файле весов нет полей: " + ", ".join(sorted(missing))
        )
    if payload["format_version"] != FORMAT_VERSION:
        raise ModelLoadError(
            f"Неподдерживаемая версия формата {payload['format_version']}"
        )

    state_dim = int(payload["state_dim"])
    action_dim = int(payload["action_dim"])
    if expected_state_dim is not None and state_dim != expected_state_dim:
        raise ModelLoadError(
            f"Размерность состояния {state_dim} не совпадает с ожидаемой "
            f"{expected_state_dim}"
        )
    if expected_action_dim is not None and action_dim != expected_action_dim:
        raise ModelLoadError(
            f"Число действий {action_dim} не совпадает с ожидаемым "
            f"{expected_action_dim}"
        )

    try:
        network = QNetwork(state_dim, action_dim, tuple(payload["hidden"]))
        network.load_state_dict(payload["state_dict"], strict=True)
    except Exception as exc:  # noqa: BLE001
        raise ModelLoadError(f"Веса не соответствуют архитектуре сети: {exc}") from exc
    return TorchQValueModel(network, device, payload.get("metadata"))