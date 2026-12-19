import torch

from ...hub import local_path
from .model import BC


def load_runtime(c):
    checkpoint = torch.load(local_path(c.inference.checkpoint), map_location=c.inference.device, weights_only=True)
    model = BC(*checkpoint['dims']).to(c.inference.device)
    model.load_state_dict(checkpoint['weights'])
    model.eval()

    def predict(observation):
        with torch.inference_mode():
            batch = {
                key: torch.as_tensor(observation[key], device=c.inference.device).unsqueeze(0)
                for key in ['observation.state', *model.cameras]
            }
            return model(batch)[0].cpu().numpy()

    predict.camera_keys = tuple(model.cameras)
    return predict
