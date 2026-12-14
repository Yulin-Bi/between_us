package com.zhijian.between.tokyo;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import androidx.activity.result.ActivityResult;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.IOException;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** The picker receives no private data. Only its one-off document grant can be written. */
@CapacitorPlugin(name = "PrivateExport")
public class PrivateExportPlugin extends Plugin {
    private boolean picking;
    private String ticket;
    private Uri document;
    private Writer writer;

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
        if (ticket == null || !ticket.equals(call.getString("ticket"))) {
            call.reject("Export expired");
            return;
        }
        try {
            String chunk = call.getString("chunk");
            if (chunk == null) throw new IOException();
            if (writer == null) {
                OutputStream out = getContext().getContentResolver().openOutputStream(document, "wt");
                if (out == null) throw new IOException();
                writer = new OutputStreamWriter(out, StandardCharsets.UTF_8);
            }
            writer.write(chunk);
            if (Boolean.TRUE.equals(call.getBoolean("last"))) {
                writer.close();
                writer = null;
                releaseDocument();
            }
            call.resolve();
        } catch (IOException | RuntimeException e) {
            releaseDocument();
            call.reject("Could not save document");
        }
    }

    @PluginMethod
    public synchronized void abort(PluginCall call) {
        if (ticket != null && ticket.equals(call.getString("ticket"))) releaseDocument();
        call.resolve();
    }

    @Override
    protected synchronized void handleOnDestroy() {
        picking = false;
        releaseDocument();
    }

    private void releaseDocument() {
        ticket = null;
        document = null;
        if (writer != null) {
            try {
                writer.close();
            } catch (IOException | RuntimeException ignored) {
                // The export has already failed or was abandoned.
            }
            writer = null;
        }
    }
}
