import time
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

# --- Configuration ---
PORT = 9101
# Update frequency in ms (1000 = 1 second)
CMD = ["/usr/bin/intel_gpu_top", "-J", "-s", "2000"]

# Global variable to store the latest parsed metrics
latest_data = {}

class GPUExporter(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/metrics":
            try:
                metrics = self.generate_prometheus_metrics()
                self.send_response(200)
                self.send_header("Content-type", "text/plain")
                self.end_headers()
                self.wfile.write(metrics.encode())
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(f"Error generating metrics: {str(e)}".encode())
        else:
            self.send_response(404)
            self.end_headers()

    def generate_prometheus_metrics(self):
        data = latest_data
        if not data:
            return "# HELP status Exporter status\n# TYPE status gauge\nstatus 0\n"

        out = []
        out.append("# HELP status Exporter status")
        out.append("# TYPE status gauge")
        out.append("status 1")

        # 1. Power (Watts)
        # Your JSON: "power": {"GPU": 0.038, "Package": 6.47, "unit": "W"}
        if "power" in data and isinstance(data["power"], dict):
            for key, val in data["power"].items():
                if key == "unit": continue
                # Clean key: "GPU" -> "gpu", "Package" -> "package"
                metric_key = key.lower()
                out.append(f'igpu_power_watts{{type="{metric_key}"}} {val}')

        # 2. Frequency (MHz)
        # Your JSON: "frequency": {"requested": 679.5, "actual": 0.0, ...}
        if "frequency" in data and isinstance(data["frequency"], dict):
            if "actual" in data["frequency"]:
                out.append(f'igpu_frequency_actual_mhz {data["frequency"]["actual"]}')
            if "requested" in data["frequency"]:
                out.append(f'igpu_frequency_requested_mhz {data["frequency"]["requested"]}')

        # 3. RC6 (Power Saving %)
        # Your JSON: "rc6": {"value": 71.7, "unit": "%"}
        if "rc6" in data and isinstance(data["rc6"], dict):
             out.append(f'igpu_rc6_percent {data["rc6"].get("value", 0)}')

        # 4. Engines (Render, Video, etc.)
        # Your JSON: "engines": {"Render/3D": {"busy": 0.0, ...}, ...}
        if "engines" in data and isinstance(data["engines"], dict):
            for eng_name, eng_stats in data["engines"].items():
                # Clean name: "Render/3D" -> "render_3d"
                clean_name = eng_name.replace("/", "_").replace(" ", "_").lower()

                if "busy" in eng_stats:
                    out.append(f'igpu_engine_busy_percent{{engine="{eng_name}"}} {eng_stats["busy"]}')
                if "sema" in eng_stats:
                    out.append(f'igpu_engine_sema_percent{{engine="{eng_name}"}} {eng_stats["sema"]}')
                if "wait" in eng_stats:
                    out.append(f'igpu_engine_wait_percent{{engine="{eng_name}"}} {eng_stats["wait"]}')

        # 5. Interrupts
        if "interrupts" in data and isinstance(data["interrupts"], dict):
            out.append(f'igpu_interrupts_total {data["interrupts"].get("count", 0)}')

        return "\n".join(out) + "\n"

def run_scraper():
    global latest_data

    # Run intel_gpu_top. text=True handles decoding.
    # We do NOT use bufsize=1 (line buffered) because we read char by char.
    process = subprocess.Popen(CMD, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    buffer = ""
    brace_count = 0
    record_started = False

    while True:
        # Read exactly 1 character
        char = process.stdout.read(1)
        if not char:
            # Process ended
            break

        # Logic to extract full JSON objects from the stream
        if char == '{':
            if brace_count == 0:
                record_started = True
            brace_count += 1

        if record_started:
            buffer += char

        if char == '}':
            brace_count -= 1
            if brace_count == 0 and record_started:
                # We have a balanced object
                try:
                    new_data = json.loads(buffer)
                    # Simple validation
                    if "period" in new_data:
                        latest_data = new_data
                except json.JSONDecodeError:
                    pass

                # Reset for next object
                buffer = ""
                record_started = False

if __name__ == "__main__":
    # Start the scraper thread
    t = Thread(target=run_scraper)
    t.daemon = True
    t.start()

    # Start the HTTP server
    print(f"Serving metrics on port {PORT}...")
    server = HTTPServer(('0.0.0.0', PORT), GPUExporter)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
