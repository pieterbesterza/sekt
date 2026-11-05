package com.sektvideo.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;

/**
 * Keeps SEKT running while clips upload, so switching to another app or turning the screen off doesn't stop them.
 * The uploads themselves run in SektMediaPlugin; this service only holds the app in the foreground with a progress
 * notification ("Uploading 2 clips · 45%") and stops itself when the last upload ends.
 */
public class UploadService extends Service {

    private static final String CHANNEL = "uploads";
    private static final int ID = 1001;
    private static volatile String text = "Getting ready";
    private static volatile int percent = -1;

    private static volatile boolean running = false;

    /** Shows the notification (starting the service the first time, while the app is in front) or updates it. */
    static void update(Context ctx, int clips, int pct) {
        text = clips == 1 ? "Uploading 1 clip" : "Uploading " + clips + " clips";
        percent = pct;
        if (running) { // already in the foreground: Android only lets us start it from the front, so just redraw
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            try {
                nm.notify(ID, build(ctx));
            } catch (SecurityException ignored) {
                // notifications turned off: the upload carries on regardless
            }
            return;
        }
        Intent i = new Intent(ctx, UploadService.class);
        try {
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i);
            else ctx.startService(i);
        } catch (Exception ignored) {
            // refused (the app was already in the background): the upload still runs while the process lives
        }
    }

    static void stop(Context ctx) {
        ctx.stopService(new Intent(ctx, UploadService.class));
    }

    private static Notification build(Context ctx) {
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26 && nm.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "Uploads", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Progress while your clips upload");
            nm.createNotificationChannel(ch);
        }
        Intent open = new Intent(ctx, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent tapToOpen = PendingIntent.getActivity(ctx, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new NotificationCompat.Builder(ctx, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat_sekt)
                .setContentTitle(text)
                .setContentText(percent >= 0 ? percent + "% · keeps going if you leave the app" : "Keeps going if you leave the app")
                .setProgress(100, Math.max(0, percent), percent < 0)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setSilent(true)
                .setContentIntent(tapToOpen)
                .setColor(0xFF88C5EC)
                .build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        ServiceCompat.startForeground(this, ID, build(this),
                Build.VERSION.SDK_INT >= 29 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC : 0);
        running = true;
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
