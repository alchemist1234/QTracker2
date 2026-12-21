"""Reference re-implementation of the legacy v2 gradient detection pipeline.

Used only for parity comparison tests against the new GRADIENT mode.
"""

from __future__ import annotations

import cv2
import numpy as np


def legacy_detect_centers(
    frame: np.ndarray,
    *,
    median_blur: int = 1,
    gaussian_blur: int = 3,
    opening_size: int = 1,
    closing_size: int = 1,
    apply_hist_eq: bool = False,
    adaptive_hist_limit: int = 0,
    bilateral_size: int = 6,
    bilateral_color: int = 75,
    bilateral_space: int = 75,
    min_area: int = 30,
    max_area: int = 3000,
    derivative_order: int = 1,
    kernel_size: int = 5,
) -> list[tuple[float, float]]:
    """Approximate legacy Analyzer.smooth/binary/get_contours (no Qt)."""
    if frame.ndim == 3:
        image_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        image_gray = frame
    if apply_hist_eq:
        image_gray = cv2.equalizeHist(image_gray)
    if adaptive_hist_limit and adaptive_hist_limit > 0:
        clahe = cv2.createCLAHE(clipLimit=adaptive_hist_limit, tileGridSize=(8, 8))
        image_gray = clahe.apply(image_gray)
    if bilateral_size != 0:
        image_gray = cv2.bilateralFilter(
            image_gray, bilateral_size, bilateral_color, bilateral_space
        )
    if median_blur > 1:
        image_gray = cv2.medianBlur(image_gray, median_blur)
    if gaussian_blur > 1:
        image_gray = cv2.GaussianBlur(
            image_gray, (gaussian_blur, gaussian_blur), 0
        )

    def sobel(image, x, y):
        sobel_result = cv2.Sobel(image, cv2.CV_64F, x, y, kernel_size)
        sobel_result = np.absolute(sobel_result)
        sobel_result = sobel_result - sobel_result.min()
        thresh = np.zeros(sobel_result.shape, np.uint8)
        thresh[sobel_result > kernel_size] = 255
        kernel = np.ones((closing_size, closing_size), np.uint8)
        thresh = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)
        kernel = np.ones((opening_size, opening_size), np.uint8)
        thresh = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel)
        return thresh

    sobel_x = sobel(image_gray, derivative_order, 0)
    sobel_y = sobel(image_gray, 0, derivative_order)
    binary = cv2.bitwise_or(sobel_x, sobel_y)
    contours, _ = cv2.findContours(binary.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    centers = []
    for contour in contours:
        moments = cv2.moments(contour)
        area = moments["m00"]
        if min_area < area <= max_area:
            cx = int(round(moments["m10"] / area))
            cy = int(round(moments["m01"] / area))
            centers.append((float(cx), float(cy)))
    return centers
