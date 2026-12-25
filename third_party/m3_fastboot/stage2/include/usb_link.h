#ifndef A7R3_USB_LINK_H
#define A7R3_USB_LINK_H

/*
 * Stage 1's exported entry points, pinned to ../../prebuilt/stage1.bin
 * (6516 B, SHA aade8d1f...). tools/check_abi.py validates the full identity.
 *
 * These are called through function pointers with the Thumb bit set:
 * calling via pointer emits BLX rN, which takes Thumb state from bit 0.
 */
#include "io.h"

#ifndef BULK_MAXPACKET
#define BULK_MAXPACKET 512
#endif


#define usb_bulk_recv           ((u32  (*)(void *, u32))       0xFE021089u)
#define usb_bulk_send           ((u32  (*)(const void *, u32)) 0xFE021195u)
#define usb_event_pump          ((void (*)(void))              0xFE020D1Du)
#define usb_bulk_abort          ((void (*)(void))              0xFE02113Du)
#define usb_bulk_recover        ((int  (*)(void))              0xFE021175u)
#define usb_bulk_enable_pending ((void (*)(void))              0xFE021039u)
#define dwc3_disconnect         ((void (*)(void))              0xFE02023Du)
#define system_reset            ((void (*)(void))              0xFE020BD5u)
#define led_heartbeat           ((void (*)(void))              0xFE020B1Du)

#define usb_bulk_error          (*(volatile int *)0xFE0219D0u)

/* Stage 1's download staging area (1 MiB). */
#define STAGE1_DL_BUF           0xFE101300u
#define STAGE1_DL_MAX           0x00100000u


#endif /* A7R3_USB_LINK_H */
