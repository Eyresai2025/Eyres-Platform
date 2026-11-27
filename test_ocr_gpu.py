
import time
import cv2
import numpy as np
import paddle
from paddleocr import TextRecognition

paddle.set_device("gpu:0")

print("GPU:", paddle.device.cuda.get_device_name())

start = time.perf_counter()

model = TextRecognition(
    model_name="PP-OCRv5_server_rec",
    device="gpu:0"
)

print("Model loading:", time.perf_counter() - start)

image = np.full((100, 350, 3), 255, dtype=np.uint8)

cv2.putText(
    image, "195/60", (15, 75),
    cv2.FONT_HERSHEY_SIMPLEX,
    2, (0, 0, 0), 3
)

for i in range(5):
    start = time.perf_counter()

    results = list(model.predict(
        input=image,
        batch_size=1
    ))

    paddle.device.cuda.synchronize()

    print(f"Run {i+1}: {time.perf_counter()-start:.3f}s")

    for result in results:
        result.print()
