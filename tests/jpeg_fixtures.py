"""Two tiny distinct 64x40 JPEGs (quality 85, like the kit's frames) embedded as base64.

Generated once with Pillow; Pillow is NOT needed to use them.
"""

import base64
from pathlib import Path

_DARK_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEP"
    "ERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4e"
    "Hh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCAAoAEADASIA"
    "AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3"
    "ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA"
    "AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK"
    "U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3"
    "uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD5aooo"
    "r6AyCiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA//9k="
)

_BRIGHT_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEP"
    "ERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4e"
    "Hh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCAAoAEADASIA"
    "AhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQA"
    "AAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3"
    "ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
    "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEA"
    "AwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSEx"
    "BhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElK"
    "U1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3"
    "uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD5aoor"
    "9WK9ivX9lbS9zNK5+U9FfqxRXP8AX/7v4lcp+U9FfqxRR9f/ALv4hyn5T0V+rFfml8Y/+SveM/8A"
    "sP33/pQ9b0MR7VtWsS1Y5Sv1Yr8p6/VisMf9n5lRCiiivPKCiiigAr80vjH/AMle8Z/9h++/9KHr"
    "9La/NL4x/wDJXvGf/Yfvv/Sh67sD8TJkcpXV/wDCy/iN/wBD/wCK/wDwcXH/AMXRRXotJ7kB/wAL"
    "L+I3/Q/+K/8AwcXH/wAXR/wsv4jf9D/4r/8ABxcf/F0UUuSPYA/4WX8Rv+h/8V/+Di4/+Lo/4WX8"
    "Rv8Aof8AxX/4OLj/AOLooo5I9gD/AIWX8Rv+h/8AFf8A4OLj/wCLrmry5ub28mvLy4lubmeRpZpp"
    "XLvI7HLMzHkkkkknrRRTUUtgP//Z"
)

JPEG_DARK = base64.b64decode(_DARK_B64)
JPEG_BRIGHT = base64.b64decode(_BRIGHT_B64)

# Two distinct 64x40 PROGRESSIVE (SOF2) JPEGs with the same content as JPEG_DARK / JPEG_BRIGHT: genuinely undecodable for the
# agent's pure-stdlib decoder (which supports baseline / extended-sequential only), so they stand for "frames that cannot be
# decoded" when Pillow is absent. Written once with Pillow (`save(..., progressive=True)`).
_DATA = Path(__file__).resolve().parent / "data"
PROGRESSIVE_DARK = (_DATA / "progressive_dark_64x40.jpg").read_bytes()
PROGRESSIVE_BRIGHT = (_DATA / "progressive_bright_64x40.jpg").read_bytes()
