#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>

typedef struct AIBinder AIBinder;
typedef struct AIBinder_Class AIBinder_Class;
typedef struct AParcel AParcel;
typedef struct AStatus AStatus;

extern AIBinder_Class *AIBinder_Class_define(
    const char *interfaceDescriptor,
    void *(*onCreate)(void *args),
    void (*onDestroy)(void *userData),
    int32_t (*onTransact)(AIBinder *binder, uint32_t code, const AParcel *in, AParcel *out));
extern AIBinder *AIBinder_new(const AIBinder_Class *clazz, void *args);
extern void AIBinder_decStrong(AIBinder *binder);
extern void AIBinder_markVintfStability(AIBinder *binder);

extern int32_t AParcel_readByte(const AParcel *parcel, int8_t *value);
extern int32_t AParcel_readString(const AParcel *parcel, void *stringData,
                                  bool (*allocator)(void *stringData, int32_t length, char **buffer));
extern int32_t AParcel_writeStrongBinder(AParcel *parcel, AIBinder *binder);
extern int32_t AParcel_writeInt32(AParcel *parcel, int32_t value);
extern int32_t AParcel_writeString(AParcel *parcel, const char *string, int32_t length);
extern int32_t AParcel_writeStatusHeader(AParcel *parcel, const AStatus *status);

extern AStatus *AStatus_newOk(void);
extern void AStatus_delete(AStatus *status);

extern int32_t AServiceManager_addService(AIBinder *binder, const char *instance);
extern bool ABinderProcess_setThreadPoolMaxThreadCount(uint32_t numThreads);
extern void ABinderProcess_startThreadPool(void);
extern void ABinderProcess_joinThreadPool(void);

static const char DESC_SUSPEND[] = "android.system.suspend.ISystemSuspend";
static const char DESC_WAKELOCK[] = "android.system.suspend.IWakeLock";
static const char SERVICE_NAME[] = "android.system.suspend.ISystemSuspend/default";
static const char IFACE_HASH[] = "082a58c2505b703702f34ab8abcb1d1b5e890be4";

enum {
    IFACE_VERSION = 1,
    IFACE_HASH_LEN = 40,
    TX_FIRST_CALL = 1,
    TX_GET_HASH = 0x00fffffe,
    TX_GET_VERSION = 0x00ffffff,
    STATUS_OK = 0,
    STATUS_UNKNOWN_TRANSACTION = -74,
};

static const AIBinder_Class *g_wl_class = NULL;
static const AIBinder_Class *g_suspend_class = NULL;

struct str_buf {
    char *ptr;
};

static void *on_create(void *args) {
    return args;
}

static void on_destroy(void *data) {
    (void)data;
}

static bool str_alloc(void *string_data, int32_t length, char **buffer) {
    struct str_buf *sb = (struct str_buf *)string_data;
    if (length <= 0) {
        sb->ptr = NULL;
        *buffer = NULL;
        return true;
    }
    char *p = (char *)malloc((size_t)length);
    if (!p) {
        sb->ptr = NULL;
        *buffer = NULL;
        return false;
    }
    sb->ptr = p;
    *buffer = p;
    return true;
}

static int32_t write_ok_status(AParcel *out) {
    AStatus *st = AStatus_newOk();
    int32_t rc = AParcel_writeStatusHeader(out, st);
    AStatus_delete(st);
    return rc;
}

static int32_t handle_meta_tx(uint32_t code, AParcel *out) {
    int32_t rc = write_ok_status(out);
    if (rc != STATUS_OK) {
        return rc;
    }
    if (code == TX_GET_VERSION) {
        return AParcel_writeInt32(out, IFACE_VERSION);
    }
    return AParcel_writeString(out, IFACE_HASH, IFACE_HASH_LEN);
}

static int32_t wakelock_on_transact(AIBinder *binder, uint32_t code, const AParcel *in, AParcel *out) {
    (void)binder;
    (void)in;
    if (code == TX_FIRST_CALL) {
        return STATUS_OK;
    }
    if (code == TX_GET_VERSION || code == TX_GET_HASH) {
        return handle_meta_tx(code, out);
    }
    return STATUS_UNKNOWN_TRANSACTION;
}

static int32_t suspend_on_transact(AIBinder *binder, uint32_t code, const AParcel *in, AParcel *out) {
    (void)binder;
    if (code == TX_FIRST_CALL) {
        int8_t wl_type = 0;
        int32_t rc = AParcel_readByte(in, &wl_type);
        if (rc != STATUS_OK) {
            return rc;
        }
        struct str_buf sb = {NULL};
        rc = AParcel_readString(in, &sb, str_alloc);
        free(sb.ptr);
        if (rc != STATUS_OK) {
            return rc;
        }
        AIBinder *wl = AIBinder_new(g_wl_class, (void *)1);
        if (!wl) {
            return -12;
        }
        AIBinder_markVintfStability(wl);
        rc = write_ok_status(out);
        if (rc == STATUS_OK) {
            rc = AParcel_writeStrongBinder(out, wl);
        }
        AIBinder_decStrong(wl);
        return rc;
    }
    if (code == TX_GET_VERSION || code == TX_GET_HASH) {
        return handle_meta_tx(code, out);
    }
    return STATUS_UNKNOWN_TRANSACTION;
}

int main(void) {
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    ABinderProcess_startThreadPool();

    g_wl_class = AIBinder_Class_define(DESC_WAKELOCK, on_create, on_destroy, wakelock_on_transact);
    g_suspend_class = AIBinder_Class_define(DESC_SUSPEND, on_create, on_destroy, suspend_on_transact);
    if (!g_wl_class || !g_suspend_class) {
        return 1;
    }

    AIBinder *svc = AIBinder_new(g_suspend_class, (void *)1);
    if (!svc) {
        return 1;
    }
    AIBinder_markVintfStability(svc);

    int32_t rc = AServiceManager_addService(svc, SERVICE_NAME);
    if (rc != STATUS_OK) {
        AIBinder_decStrong(svc);
        return 1;
    }

    ABinderProcess_joinThreadPool();
    AIBinder_decStrong(svc);
    return 0;
}
