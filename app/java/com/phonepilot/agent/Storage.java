package com.phonepilot.agent;

import android.os.Environment;
import android.os.StatFs;

/** Internal storage free/total bytes. */
public final class Storage {
    private Storage() {}

    /** @return {freeBytes, totalBytes}; zeros if unavailable. */
    public static long[] info() {
        try {
            StatFs s = new StatFs(Environment.getDataDirectory().getPath());
            return new long[]{s.getAvailableBytes(), s.getTotalBytes()};
        } catch (Throwable t) {
            return new long[]{0, 0};
        }
    }
}
