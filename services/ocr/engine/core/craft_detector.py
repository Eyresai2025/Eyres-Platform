"""CRAFT-only detector with a single loaded checkpoint per inspection run."""
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np


class CraftDetector:
    def __init__(self, model_path, profile, log=print):
        import torch
        from .craft import CRAFT
        self.torch = torch
        self.profile = profile
        self.log = log
        self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        net = CRAFT(pretrained=False)
        state = torch.load(str(Path(model_path)), map_location='cpu', weights_only=True)
        net.load_state_dict(OrderedDict((k.removeprefix('module.'), v) for k, v in state.items()))
        self.net = net.eval()
        try:
            self.net.to(self.device)
        except RuntimeError:
            if self.device.type != 'cuda':
                raise
            self.device = torch.device('cpu')
            self.net.to(self.device)
            self.log('CRAFT CUDA initialization failed; using CPU.')
        self.log(f'CRAFT checkpoint loaded on {self.device}.')

    def detect(self, rgb):
        from . import craft_utils, imgproc
        torch = self.torch
        p = self.profile
        resized, ratio, _ = imgproc.resize_aspect_ratio(rgb, p['canvas_size'], interpolation=cv2.INTER_LINEAR, mag_ratio=p['mag_ratio'])
        tensor = torch.from_numpy(imgproc.normalizeMeanVariance(resized)).permute(2, 0, 1).unsqueeze(0)
        try:
            with torch.inference_mode():
                y, _ = self.net(tensor.to(self.device))
        except RuntimeError as exc:
            if self.device.type != 'cuda':
                raise
            self.log(f'CRAFT CUDA inference failed; retrying on CPU: {exc}')
            self.device = torch.device('cpu')
            self.net.to(self.device)
            with torch.inference_mode():
                y, _ = self.net(tensor)
        boxes, _ = craft_utils.getDetBoxes(y[0, :, :, 0].detach().cpu().numpy(), y[0, :, :, 1].detach().cpu().numpy(),
                                         p['text_threshold'], p['link_threshold'], p['low_text'], p['poly'])
        return [np.asarray(box, dtype=np.float32) for box in craft_utils.adjustResultCoordinates(boxes, 1 / ratio, 1 / ratio)]
