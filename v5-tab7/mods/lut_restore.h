#ifndef LUT_RESTORE_H
#define LUT_RESTORE_H

#define LUT_RESTORE_PATH "/tmp_bt/mods/lut_poff.ptr"
#define LUT_SHUTDOWN_PATH "/tmp_bt/mods/lut_shutdown"
#define LUT_RESET_LOCK_PATH "/tmp_bt/mods/lut_reset.lock"
#define LUT_RESTORE_MAGIC 0x504f4646u /* POFF */

/* Records with a third word expose a separate SafeReset callback and return shutdown status. */
#endif
