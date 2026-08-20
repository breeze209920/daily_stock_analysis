import re

file_path = "src/core/pipeline.py"
with open(file_path, "r") as f:
    content = f.read()

# Comment out the _auto_track_prediction call
content = content.replace("self._auto_track_prediction(result, report_type.value)", "# self._auto_track_prediction(result, report_type.value)")

with open(file_path, "w") as f:
    f.write(content)
