"""
HTTP request handler for the animation server.
"""

import json
import time
import urllib.parse
import http.server
import traceback
import bpy
from ..core.utils import get_cached_armatures, get_cached_armature_hash, get_object_by_name
from .guard import from_web_page
from .requests import (
    pending_requests,
    pending_responses,
)


def _note_activity():
    """Mastery: remember when Studio last called, for the HUD's Studio status."""
    from .requests import activity
    activity["last"] = time.monotonic()


class AnimationHandler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler for animation server endpoints"""

    def get_available_armatures(self):
        """Get list of available armatures and their properties"""
        # Use cached armature list for better performance
        cached_armatures = get_cached_armatures()
        armatures = []
        for armature_name in cached_armatures:
            obj = get_object_by_name(armature_name)
            if obj:  # Double-check object still exists
                armature_info = {
                    "name": obj.name,
                    "bones": [bone.name for bone in obj.data.bones],
                    "num_bones": len(obj.data.bones),
                    "has_animation": bool(
                        obj.animation_data and obj.animation_data.action
                    ),
                    "frame_range": [
                        bpy.context.scene.frame_start,
                        bpy.context.scene.frame_end,
                    ]
                    if obj.animation_data
                    else None,
                }
                armatures.append(armature_info)
        return armatures

    def parse_request(self):
        """Mastery: every request comes through here first; one from a web page stops here."""
        if not super().parse_request():
            return False
        if from_web_page(self.headers):
            self.send_error(403, "Web pages can't use this link")
            return False
        return True

    def do_GET(self):
        _note_activity()
        """Handle GET requests"""
        if self.path.startswith("/animation_status"):
            query_components = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query
            )
            armature_name = query_components.get("armature", [None])[0]
            # Use unquote_plus to handle both %20 and + for spaces consistently
            if armature_name:
                armature_name = urllib.parse.unquote_plus(armature_name)
            last_known_hash = query_components.get("last_known_hash", [""])[0]

            if not armature_name:
                self.send_detailed_error(
                    400, "Bad Request", "Armature name not provided"
                )
                return

            obj = get_object_by_name(armature_name)
            if not (obj and obj.type == "ARMATURE"):
                self.send_detailed_error(404, "Not Found", "Armature not found")
                return

            # Always use cached combined hash (action + timeline) - the caching mechanism handles staleness
            current_hash = get_cached_armature_hash(armature_name)

            has_update = current_hash != last_known_hash

            response_data = {
                "has_update": has_update,
                "hash": current_hash,
            }

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(response_data).encode("utf-8"))
            return

        elif self.path == "/list_armatures":
            print("Blender Addon: Received GET request for /list_armatures")
            try:
                task_id = str(time.time())
                # Add a specific request for listing armatures
                pending_requests.append(("list_armatures", task_id))
                print(f"Blender Addon: Queued task {('list_armatures', task_id)}")

                # Process immediately to avoid timer delay
                from .requests import process_pending_requests

                process_pending_requests()

                start_time = time.time()
                while task_id not in pending_responses:
                    if time.time() - start_time > 5:  # 5 second timeout
                        print("Blender Addon: Request for /list_armatures timed out.")
                        self.send_detailed_error(408, "Request timeout")
                        return
                    time.sleep(0.01)

                print(f"Blender Addon: Found response for task {task_id}")
                success, data = pending_responses.pop(task_id)

                if not success:
                    print(f"Blender Addon: Task {task_id} failed. Sending 500 error.")
                    self.send_detailed_error(500, data)
                    return

                # Send response from main thread
                print(
                    f"Blender Addon: Sending success response for /list_armatures. Data length: {len(data)}"
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)  # data is already encoded
            except Exception as e:
                error_msg = f"Server error: {str(e)}"
                print(error_msg)
                traceback.print_exc()
                self.send_detailed_error(500, error_msg)

            return

        elif self.path in ("/parts_watch", "/parts_state"):
            # Mastery: Studio saves the missing parts of a rig to a file: look for it, and how that went
            from ... import missing_parts

            answer = missing_parts.watch() if self.path == "/parts_watch" else missing_parts.state()
            body = json.dumps(answer).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif self.path == "/copied":
            # Mastery: the animation Copy to clipboard copied last, as it is on the clipboard
            from .requests import copied

            body = copied["text"].encode("ascii")
            if not body:
                self.send_detailed_error(404, "Nothing was copied yet")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif self.path == "/rigkit_outbox":
            # Mastery: what Blender's Save to Studio / Send joints buttons queued
            from .requests import take_outbox

            body = json.dumps(take_outbox(self.headers.get("X-Mastery-Rig") != "0")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif self.path.startswith("/get_bone_rest/"):
            armature_name_encoded = self.path.split("/")[-1]
            # Use quote_plus to handle both %20 and + for spaces consistently
            armature_name = urllib.parse.unquote_plus(armature_name_encoded)
            try:
                task_id = str(time.time())
                pending_requests.append(("get_bone_rest", task_id, armature_name))

                # Process immediately to avoid timer delay
                from .requests import process_pending_requests

                process_pending_requests()

                start_time = time.time()
                while task_id not in pending_responses:
                    if time.time() - start_time > 5:
                        self.send_detailed_error(408, "Request timeout")
                        return
                    time.sleep(0.01)

                success, data = pending_responses.pop(task_id)

                if not success:
                    self.send_detailed_error(500, data)
                    return

                # Send JSON data
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            except Exception as e:
                error_msg = f"Server error: {str(e)}"
                print(error_msg)
                traceback.print_exc()
                self.send_detailed_error(500, error_msg)

            return

        elif self.path.startswith("/export_animation/"):
            parsed_url = urllib.parse.urlparse(self.path)
            armature_name_encoded = parsed_url.path.split("/")[-1]
            # Use quote_plus to handle both %20 and + for spaces consistently
            armature_name = urllib.parse.unquote_plus(armature_name_encoded)
            try:
                task_id = str(time.time())
                live_preview = urllib.parse.parse_qs(parsed_url.query).get("live_preview", ["0"])[0] == "1"
                pending_requests.append(("export_animation", task_id, armature_name, None, live_preview))

                # Process immediately to avoid timer delay
                from .requests import process_pending_requests

                process_pending_requests()

                start_time = time.time()
                while task_id not in pending_responses:
                    if time.time() - start_time > 5:
                        self.send_detailed_error(408, "Request timeout")
                        return
                    time.sleep(0.01)

                success, data = pending_responses.pop(task_id)

                if not success:
                    self.send_detailed_error(500, data)
                    return

                # Send binary data directly without base64 encoding
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)  # data should already be bytes

            except Exception as e:
                error_msg = f"Server error: {str(e)}"
                print(error_msg)
                traceback.print_exc()
                self.send_detailed_error(500, error_msg)

        else:
            self.send_detailed_error(404, "Not Found", "Invalid endpoint")

    def do_POST(self):
        _note_activity()
        """Handle POST requests for importing animations from Roblox"""
        if self.path.startswith("/export_animation_delta/"):
            parsed_url = urllib.parse.urlparse(self.path)
            armature_name = urllib.parse.unquote_plus(parsed_url.path.split("/")[-1])
            try:
                content_length = int(self.headers.get("Content-Length", 0) or 0)
                request_data = json.loads(self.rfile.read(content_length).decode("utf-8")) if content_length else {}
                target_bone_rest = request_data.get("target_bone_rest") if isinstance(request_data, dict) else None
                base_hash = request_data.get("base_hash", "") if isinstance(request_data, dict) else ""
                task_id = str(time.time())
                pending_requests.append(("export_animation", task_id, armature_name,
                                        target_bone_rest, False, base_hash))
                from .requests import process_pending_requests
                process_pending_requests()
                start_time = time.time()
                while task_id not in pending_responses:
                    if time.time() - start_time > 5:
                        self.send_detailed_error(408, "Request timeout")
                        return
                    time.sleep(0.01)
                success, data = pending_responses.pop(task_id)
                if not success:
                    self.send_detailed_error(500, data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as exc:
                self.send_detailed_error(500, str(exc))
                traceback.print_exc()

        elif self.path.startswith("/export_animation/"):
            parsed_url = urllib.parse.urlparse(self.path)
            armature_name_encoded = parsed_url.path.split("/")[-1]
            armature_name = urllib.parse.unquote_plus(armature_name_encoded)

            try:
                content_length = int(self.headers.get("Content-Length", 0) or 0)
                target_bone_rest = None
                live_preview = urllib.parse.parse_qs(parsed_url.query).get("live_preview", ["0"])[0] == "1"
                if content_length > 0:
                    post_data = self.rfile.read(content_length)
                    request_data = json.loads(post_data.decode("utf-8"))
                    if isinstance(request_data, dict):
                        target_bone_rest = request_data.get("target_bone_rest")

                task_id = str(time.time())
                clip = urllib.parse.parse_qs(parsed_url.query).get("clip", [""])[0]
                pending_requests.append(
                    ("export_clip", task_id, armature_name, target_bone_rest, clip) if clip
                    else ("export_animation", task_id, armature_name, target_bone_rest, live_preview)
                )

                from .requests import process_pending_requests

                process_pending_requests()

                start_time = time.time()
                while task_id not in pending_responses:
                    if time.time() - start_time > 5:
                        self.send_detailed_error(408, "Request timeout")
                        return
                    time.sleep(0.01)

                success, data = pending_responses.pop(task_id)
                if not success:
                    self.send_detailed_error(500, data)
                    return

                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            except Exception as e:
                error_msg = f"Server error: {str(e)}"
                print(error_msg)
                traceback.print_exc()
                self.send_detailed_error(500, error_msg)

        elif self.path == "/rigkit_said":
            # Mastery: how that went in Studio, shown on the HUD
            from .requests import studio_said

            try:
                said = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
                studio_said.update(text=str(said.get("text", ""))[:300], bad=bool(said.get("bad")))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
                from ...hud import tag_redraw

                tag_redraw()
            except Exception as e:
                self.send_detailed_error(400, str(e))

        elif self.path.startswith(("/rig_missing", "/rig_piece")):
            # Mastery: before a rig: which of its meshes and images Roblox won't give Blender, then those, read by Studio
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                from ..rig import studio_pieces

                data = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/rig_missing"):
                    answer = studio_pieces.missing(data)
                else:
                    answer = studio_pieces.take(query["kind"][0], query["id"][0], data) or {}
                body = json.dumps(answer).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                pass
            except Exception as e:
                traceback.print_exc()
                self.send_detailed_error(400, str(e))

        elif self.path.startswith("/import_rig"):
            # Mastery: a rig sent from Studio, as the bytes of its .rbxm
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            name = query.get("name", ["Rig"])[0]
            try:
                from .requests import import_rig_bytes

                data = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.dumps(import_rig_bytes(name, data)).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except ConnectionError:
                pass  # Studio stopped waiting; the rig is in the scene all the same
            except Exception as e:
                traceback.print_exc()
                self.send_detailed_error(500, str(e))

        elif self.path.startswith("/import_animation"):
            # Parse target armature from query parameters
            query_components = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query
            )
            target_armature = query_components.get("armature", [None])[0]
            # Use unquote_plus to handle both %20 and + for spaces consistently
            if target_armature:
                target_armature = urllib.parse.unquote_plus(target_armature)

            content_length = int(self.headers["Content-Length"])
            post_data = self.rfile.read(content_length)

            try:
                import zlib

                # Try to decompress, assuming zlib compressed data first
                try:
                    decompressed = zlib.decompress(post_data, 16 + zlib.MAX_WBITS)
                except zlib.error:
                    # If decompression fails, assume it's raw JSON
                    decompressed = post_data

                animation_data = json.loads(decompressed.decode("utf-8"))

                # Queue import operation for main thread with target armature
                task_id = str(time.time())
                pending_requests.append(
                    ("import", task_id, animation_data, target_armature)
                )

                # Process immediately to avoid timer delay
                from .requests import process_pending_requests

                process_pending_requests()

                # Wait for response
                start_time = time.time()
                while task_id not in pending_responses:
                    if time.time() - start_time > 5:
                        self.send_detailed_error(408, "Request timeout")
                        return
                    time.sleep(0.01)

                success, message = pending_responses.pop(task_id)

                if success:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": True, "note": message}).encode())  # Mastery: note
                else:
                    self.send_detailed_error(500, message)

            except Exception as e:
                self.send_detailed_error(500, str(e))
                traceback.print_exc()
        else:
            self.send_detailed_error(404, "Not Found")

    def send_detailed_error(self, code, message, details=None):
        """Send an error with detailed information"""
        print(
            f"Blender Addon: Sending error - Code: {code}, Message: {message}, Details: {details}"
        )
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()

        error_data = {
            "error": True,
            "code": code,
            "message": message,
            "details": details,
        }

        self.wfile.write(json.dumps(error_data).encode("utf-8"))
