package com.sektvideo.app;

import android.app.Activity;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.provider.MediaStore;
import android.provider.OpenableColumns;

import androidx.activity.result.ActivityResult;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * "Share to SEKT" and native uploads.
 *
 * Android's share sheet hands us content:// links to videos and photos (Gallery, Files, WhatsApp …). We keep them
 * until the web app asks for them, and upload them from here rather than from the WebView: the bytes stream straight
 * from the gallery to Cloud Storage (nothing is copied or loaded into memory) and the upload keeps going while the
 * screen is off. Uploads use the same resumable session as the website: 8 MB chunks, and after a dropped connection
 * we ask the session how much arrived and carry on.
 */
@CapacitorPlugin(name = "SektMedia")
public class SektMediaPlugin extends Plugin {

    private static final int CHUNK = 32 * 256 * 1024; // multiples of 256 KiB, as Cloud Storage requires
    private static final Pattern RANGE = Pattern.compile("bytes=0-(\\d+)");

    private final List<JSObject> shared = new ArrayList<>();
    private final ExecutorService uploads = Executors.newFixedThreadPool(2);
    // uri -> [sent, total] of every upload in flight: the notification shows their combined progress
    private final Map<String, long[]> active = new HashMap<>();

    @Override
    public void load() {
        collect(getActivity().getIntent());
    }

    @Override
    protected void handleOnNewIntent(Intent intent) {
        super.handleOnNewIntent(intent);
        if (collect(intent)) notifyListeners("shared", new JSObject(), true);
    }

    private boolean collect(Intent intent) {
        if (intent == null) return false;
        List<Uri> uris = new ArrayList<>();
        String action = intent.getAction();
        if (Intent.ACTION_SEND.equals(action)) {
            Uri u = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (u != null) uris.add(u);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> list = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) uris.addAll(list);
        }
        if (uris.isEmpty()) return false;
        synchronized (shared) {
            for (Uri u : uris) {
                JSObject clip = describe(u);
                if (clip != null) shared.add(clip);
            }
        }
        intent.setAction(Intent.ACTION_MAIN); // handled: recreating the activity doesn't share the same clips again
        return true;
    }

    private JSObject describe(Uri uri) {
        ContentResolver cr = getContext().getContentResolver();
        String name = null;
        long size = -1;
        try (Cursor c = cr.query(uri, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                if (!c.isNull(0)) name = c.getString(0);
                if (!c.isNull(1)) size = c.getLong(1);
            }
        } catch (Exception ignored) {
            // some apps share links without these columns
        }
        if (size <= 0) {
            try (AssetFileDescriptor fd = cr.openAssetFileDescriptor(uri, "r")) {
                if (fd != null) size = fd.getLength();
            } catch (Exception ignored) {
                // unknown size: the clip is skipped below
            }
        }
        if (size <= 0) return null;
        String type = cr.getType(uri);
        JSObject clip = new JSObject();
        clip.put("uri", uri.toString());
        clip.put("name", name != null ? name : uri.getLastPathSegment());
        clip.put("size", size);
        clip.put("type", type != null ? type : "");
        return clip;
    }

    /**
     * Android's photo picker (no storage permission needed): videos and photos, several at once. Resolves with the
     * picked clips in the same shape as shared ones; an empty list when the person backs out.
     */
    @PluginMethod
    public void pickMedia(PluginCall call) {
        Intent intent;
        if (Build.VERSION.SDK_INT >= 33) {
            intent = new Intent(MediaStore.ACTION_PICK_IMAGES); // shows videos and photos
            intent.putExtra(MediaStore.EXTRA_PICK_IMAGES_MAX, Math.min(50, MediaStore.getPickImagesMaxLimit()));
        } else {
            intent = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
            intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"video/*", "image/*"});
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        }
        startActivityForResult(call, intent, "picked");
    }

    @ActivityCallback
    private void picked(PluginCall call, ActivityResult result) {
        JSArray list = new JSArray();
        Intent data = result.getData();
        if (result.getResultCode() == Activity.RESULT_OK && data != null) {
            List<Uri> uris = new ArrayList<>();
            ClipData clips = data.getClipData();
            if (clips != null) {
                for (int i = 0; i < clips.getItemCount(); i++) uris.add(clips.getItemAt(i).getUri());
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            for (Uri u : uris) {
                JSObject clip = describe(u);
                if (clip != null) list.put(clip);
            }
        }
        JSObject r = new JSObject();
        r.put("clips", list);
        call.resolve(r);
    }

    /** The clips shared with SEKT since the last call (each one is returned once). */
    @PluginMethod
    public void takeShared(PluginCall call) {
        JSArray list = new JSArray();
        synchronized (shared) {
            for (JSObject c : shared) list.put(c);
            shared.clear();
        }
        JSObject r = new JSObject();
        r.put("clips", list);
        call.resolve(r);
    }

    /** Uploads one shared clip to a resumable session URL. Progress arrives as "progress" events. */
    @PluginMethod
    public void upload(PluginCall call) {
        String uri = call.getString("uri");
        String url = call.getString("url");
        Double size = call.getDouble("size");
        if (uri == null || url == null || size == null) {
            call.reject("uri, url and size are required");
            return;
        }
        synchronized (active) {
            active.put(uri, new long[]{0, size.longValue()});
        }
        refreshNotification();
        uploads.execute(() -> {
            try {
                resumable(Uri.parse(uri), url, size.longValue(), uri);
                call.resolve();
            } catch (Exception e) {
                call.reject(e.getMessage() != null ? e.getMessage() : "Upload failed");
            } finally {
                synchronized (active) {
                    active.remove(uri);
                }
                refreshNotification();
            }
        });
    }

    private long lastNotified = 0;

    /** The foreground notification: how many clips are on their way and how far along they are together. */
    private void refreshNotification() {
        int n;
        long sent = 0, total = 0;
        synchronized (active) {
            n = active.size();
            for (long[] a : active.values()) {
                sent += a[0];
                total += a[1];
            }
        }
        if (n == 0) {
            UploadService.stop(getContext());
            return;
        }
        long now = System.currentTimeMillis();
        if (now - lastNotified < 1000 && sent > 0) return; // at most once a second
        lastNotified = now;
        UploadService.update(getContext(), n, total > 0 ? (int) (sent * 100 / total) : -1);
    }

    private void resumable(Uri uri, String url, long size, String key) throws Exception {
        long offset = 0;
        int failures = 0;
        while (offset < size) {
            try {
                offset = sendChunk(uri, url, offset, (int) Math.min(CHUNK, size - offset), size, key);
                failures = 0;
            } catch (Refused e) {
                throw e;
            } catch (IOException e) {
                if (++failures > 10) throw new IOException("The upload kept failing. Check your connection and try again.");
                Thread.sleep(Math.min(30_000L, 1000L << (failures - 1)));
                try {
                    offset = sendChunk(uri, url, 0, 0, size, key); // where did we get to?
                } catch (IOException ignored) {
                    // still down: the next loop retries from the same offset
                }
            }
        }
    }

    /** Sends [start, start+len) and returns how much the session now holds (all of it when finished). */
    private long sendChunk(Uri uri, String url, long start, int len, long total, String key) throws IOException {
        HttpURLConnection http = (HttpURLConnection) new URL(url).openConnection();
        try {
            http.setRequestMethod("PUT");
            http.setConnectTimeout(20_000);
            http.setReadTimeout(60_000);
            http.setDoOutput(true);
            http.setFixedLengthStreamingMode(len);
            http.setRequestProperty("Content-Range", len > 0 ? "bytes " + start + "-" + (start + len - 1) + "/" + total : "bytes */" + total);
            if (len > 0) {
                try (InputStream in = getContext().getContentResolver().openInputStream(uri); OutputStream out = http.getOutputStream()) {
                    if (in == null) throw new Refused("The clip can't be read any more. Share it again.");
                    long skip = start;
                    while (skip > 0) {
                        long s = in.skip(skip);
                        if (s <= 0) throw new Refused("The clip changed while uploading. Share it again.");
                        skip -= s;
                    }
                    byte[] buf = new byte[256 * 1024];
                    int sent = 0;
                    long lastEvent = 0;
                    while (sent < len) {
                        int n = in.read(buf, 0, Math.min(buf.length, len - sent));
                        if (n < 0) throw new Refused("The clip is shorter than expected. Share it again.");
                        out.write(buf, 0, n);
                        sent += n;
                        long now = System.currentTimeMillis();
                        if (now - lastEvent > 250 || sent == len) {
                            lastEvent = now;
                            JSObject p = new JSObject();
                            p.put("uri", key);
                            p.put("sent", start + sent);
                            p.put("total", total);
                            notifyListeners("progress", p);
                            synchronized (active) {
                                long[] a = active.get(key);
                                if (a != null) a[0] = start + sent;
                            }
                            refreshNotification();
                        }
                    }
                }
            } else {
                http.getOutputStream().close();
            }
            int code = http.getResponseCode();
            if (code == 200 || code == 201) return total;
            if (code == 308) {
                Matcher m = RANGE.matcher(String.valueOf(http.getHeaderField("Range")));
                return m.find() ? Long.parseLong(m.group(1)) + 1 : 0;
            }
            if (code >= 400 && code < 500 && code != 408 && code != 429) {
                throw new Refused(code == 404 || code == 410 ? "The upload expired. Please try again." : "Upload refused (" + code + ")");
            }
            throw new IOException("Upload interrupted (" + code + ")");
        } finally {
            http.disconnect();
        }
    }

    /** A failure that retrying won't fix. */
    private static class Refused extends IOException {
        Refused(String message) {
            super(message);
        }
    }
}
