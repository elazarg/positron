/* A fresh challenge for each object. The Linux peer authenticates it and
 * returns the same nonce under a different label. No data input or output. */
#include "wifi_mac.h"
enum { MESSAGE_BYTES=72 };
#if LINKED
/* Each object is allowed its challenge plus 27 submissions, including
 * retries. Only the resident variant can wrap the descriptor ring. */
#if RESIDENT
static u32 first_challenge;
#if HANDBOOK
/* Allow three challenges, 384 reads and the bounded receipt sends. */
#define DATA_MS 20000u
#define SEND_END (first_challenge+2+READ_LIMIT+RECEIPT_LIMIT)
#else
#define DATA_MS 1200u
#define SEND_END (first_challenge+27)
#endif
#else
enum { OBJECTS=8, SERIES_MS=2600, SEND_LIMIT=224 };
_Static_assert(SEND_LIMIT==(COUNT-TFD-1)*32,"seven descriptor pages");
#define SEND_END (challenge_step+27)
#define DATA_MS SERIES_MS
#endif
static u32 challenge_step=5; /* Handshake entries 1..4 precede all object traffic. */
#define CHALLENGE_STEP challenge_step
#else
#define CHALLENGE_STEP 5u
#define SEND_END 32u
#define DATA_MS 750u
#endif
static const u8 message_llc[8]={170,170,3,0,0,0,0x88,0xb5};
#if TRANSFER
#if RETRY_LIBRARY
static int duplicate_reply(const volatile u8 *b,u32 n);
#endif
#include "wifi_transfer.h"
#endif
static struct {
    u32 sent, protected_rx, status, length, checked, matched, verified, elapsed_us;
} message;
static struct {
    u8 request[MESSAGE_BYTES], reply[MESSAGE_BYTES];
} challenge_data;

#if RETRY_LIBRARY
/* An earlier reply can arrive after the repeated challenge succeeded. */
static int duplicate_reply(const volatile u8 *b,u32 n) {
    return challenge_step!=first_challenge && n==MESSAGE_BYTES &&
        same_bytes(b,challenge_data.reply,MESSAGE_BYTES);
}
#endif

static void sign_message(const u8 *pmk) {
    static const u8 label[]="POSITRON Wi-Fi check v1";
    u8 context[sizeof(label)-1+36], key[32];
    copy(context,label,sizeof(label)-1);
    copy(context+sizeof(label)-1,network,24);
    copy(context+sizeof(label)+23,owner,6);
    copy(context+sizeof(label)+29,local,6);
    mac256(key,pmk,context,sizeof(context));
#if TRANSFER
#if HANDBOOK
    copy(challenge_data.request,(const u8 *)(LIBRARY ? "POS1OPEN" : "POS1BOOK"),8);
#else
    copy(challenge_data.request,(const u8 *)(RESIDENT ? "POS1LIVE" : LINKED ? "POS1FLOW" : "POS1TEST"),8);
#endif
    start_transfer(key,challenge_data.request+8);
#else
    copy(challenge_data.request,(const u8 *)"POS1PING",8);
#endif
    copy(challenge_data.reply,(const u8 *)"POS1PONG",8);
    copy(challenge_data.reply+8,challenge_data.request+8,32);
    mac256(challenge_data.request+40,key,challenge_data.request,40);
    mac256(challenge_data.reply+40,key,challenge_data.reply,40);
    erase(key,sizeof(key));
}

/* The first encrypted transmission on each fresh pairwise key uses PN 1.
 * The firmware adds the authentication tag, the host supplies the IV. */
static u32 message_body(u32 *c,u8 *m,u32 step) {
    static const u8 iv[8]={1,0,0,0x20};
    m[1]=0x41;
    c[5]=2<<8; /* TX_CMD_SEC_CCM */
    copy((u8 *)(c+6),handshake.ptk+32,16);
    copy(m+24,iv,8);
    copy(m+32,message_llc,8);
#if TRANSFER
#if RESIDENT
    /* Descriptor indices wrap. The association-wide packet number never
     * wraps. The object limit keeps it comfortably below 2^32. */
    put(m+24,step-4);
    put(m+28,(step-4)>>16);
#else
    if (step>5) m[24]=step-4;
#endif
    if (step>CHALLENGE_STEP) {
        return 16+transfer_body(m+40);
    }
#else
    (void)step;
#endif
    copy(m+40,challenge_data.request,MESSAGE_BYTES);
    return 16+MESSAGE_BYTES;
}

/* The outer receiver checked CRC, channel, buffer bounds and both peers.
 * This station advertises no QoS. Accept a single unfragmented unicast
 * from our owner with a nonzero packet number, CCMP and a verified MIC. */
static void receive_message(const volatile u8 *m,u32 n,u32 status,u32 descriptor) {
    if (message.verified || !message.sent || link_test.tx!=CHALLENGE_STEP || !wpa.fourth ||
        m[0]!=8 || (m[1]&0xc7)!=0x42 || (m[22]&15) ||
        !same_bytes(m+16,owner,6)) return;
    message.protected_rx++;
    message.length=n;
    message.status=status&0xfff;
    u32 trailer=(descriptor>>19)&30; /* MIC/CRC length in two-byte units */
    if ((status&0xfcf)!=0xa4f || (descriptor&(1u<<30)) ||
        n!=40+MESSAGE_BYTES+trailer || m[26] || m[27]!=0x20 ||
        !(m[24]|m[25]|m[28]|m[29]|m[30]|m[31])) return;
    message.checked=1;
    if (!same_bytes(m+32,message_llc,8)) return;
    message.matched=1;
    u32 diff=0;
    for (u32 i=0;i<MESSAGE_BYTES;i++) diff|=challenge_data.reply[i]^m[40+i];
#if LINKED
    if (packet_number(m+24)<=object.pn) return;
#endif
    if (!diff) {
        message.verified=MESSAGE_BYTES;
#if TRANSFER
        object.pn=packet_number(m+24);
#endif
    }
}
