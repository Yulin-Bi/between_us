package com.zhijian.between.tokyo;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.provider.DocumentsContract;
import java.io.File;
import androidx.activity.result.ActivityResult;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.IOException;
import java.io.OutputStream;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** The picker receives no private data. Only its one-off document grant can be written. */
@CapacitorPlugin(name = "PrivateExport")
public class PrivateExportPlugin extends Plugin {
    private boolean picking;
    private String ticket;
    private Uri document;
    private RandomAccessFile staging;
    private boolean copying;
    private volatile boolean cancelled;

    @PluginMethod
    public synchronized void choose(PluginCall call) {
        // Never send export chunks through a bridge configured to log method arguments.
        if (getBridge().getConfig().isLoggingEnabled() || picking || ticket != null) {
            call.reject("Document export unavailable");
            return;
        }
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE)
            .setType("application/json")
            .putExtra(Intent.EXTRA_TITLE, "between-private-export.json");
        picking = true;
        try {
            startActivityForResult(call, intent, "documentChosen");
        } catch (RuntimeException e) {
            picking = false;
            call.reject("Document picker unavailable");
        }
    }

    @ActivityCallback
    private synchronized void documentChosen(PluginCall call, ActivityResult result) {
        if (call == null || !picking) return;
        picking = false;
        JSObject response = new JSObject();
        if (result.getResultCode() == Activity.RESULT_CANCELED) {
            response.put("cancelled", true);
        } else {
            Intent data = result.getData();
            Uri uri = data == null ? null : data.getData();
            if (result.getResultCode() != Activity.RESULT_OK || uri == null || !"content".equals(uri.getScheme())) {
                call.reject("Invalid document");
                return;
            }
            ticket = UUID.randomUUID().toString();
            document = uri;
            response.put("ticket", ticket);
        }
        call.resolve(response);
    }

    // Plugin methods run on the Capacitor worker. Only the empty choose() call
    // crosses an Activity boundary, so no JSON enters saved instance state.
    @PluginMethod
    public synchronized void write(PluginCall call) {
        if (ticket == null || copying || !ticket.equals(call.getString("ticket"))) {
            call.reject("Export expired");
            return;
        }
        try {
            String chunk = call.getString("chunk");
            if (chunk == null) throw new IOException();
            if (staging == null) {
                // Unlink before the first private byte. Even abrupt process death
                // releases this descriptor without leaving an app-cache file.
                File temp = File.createTempFile("private-export-", ".tmp", getContext().getCacheDir());
                staging = new RandomAccessFile(temp, "rw");
                if (!temp.delete()) throw new IOException();
            }
            staging.write(chunk.getBytes(StandardCharsets.UTF_8));
            if (Boolean.TRUE.equals(call.getBoolean("last"))) {
                // Only publish after all account checks, pages and JSON have succeeded.
                // Keep the Capacitor worker free to receive abort() while SAF
                // writes to a slow provider. Only this thread owns the file now.
                copying = true;
                new Thread(() -> publish(call), "private-export-copy").start();
                return;
            }
            call.resolve();
        } catch (IOException | RuntimeException e) {
            releaseDocument(false);
            call.reject("Could not save document");
        }
    }

    private void publish(PluginCall call) {
        boolean complete = false;
        try {
            staging.seek(0);
            if (cancelled) throw new IOException();
            try (OutputStream out = getContext().getContentResolver().openOutputStream(document, "wt")) {
                if (out == null) throw new IOException();
                byte[] block = new byte[65536];
                int count;
                while (!cancelled && (count = staging.read(block)) != -1) {
                    out.write(block, 0, count);
                }
            }
            complete = true;
        } catch (IOException | RuntimeException ignored) {
            // A short or failed write is cleaned up like a cancelled export.
        }
        synchronized (this) {
            boolean saved = complete && !cancelled;
            releaseDocument(saved);
            if (saved) call.resolve();
            else call.reject("Could not save document");
        }
    }

    @PluginMethod
    public synchronized void abort(PluginCall call) {
        if (ticket != null && ticket.equals(call.getString("ticket"))) cancelExport();
        call.resolve();
    }

    @Override
    protected synchronized void handleOnDestroy() {
        picking = false;
        cancelExport();
    }

    private void cancelExport() {
        if (copying) cancelled = true;
        else releaseDocument(false);
    }

    private void releaseDocument(boolean saved) {
        copying = false;
        cancelled = false;
        Uri target = document;
        ticket = null;
        document = null;
        if (staging != null) {
            try {
                staging.close();
            } catch (IOException ignored) {
                // The local temp file has already been unlinked.
            }
            staging = null;
        }
        if (saved || target == null) return;
        // SAF providers do not support atomic replacement uniformly.
        // Remove the newly created document or truncate on providers without delete.
        try {
            if (DocumentsContract.deleteDocument(getContext().getContentResolver(), target)) return;
        } catch (IOException | RuntimeException ignored) {
            // Try truncation below.
        }
        try (OutputStream empty = getContext().getContentResolver().openOutputStream(target, "wt")) {
            if (empty != null) empty.flush();
        } catch (IOException | RuntimeException ignored) {
            // The provider may be offline or access may have expired.
        }
    }
}
