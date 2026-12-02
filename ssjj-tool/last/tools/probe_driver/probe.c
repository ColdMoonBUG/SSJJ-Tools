/*
 * SSJJ 检测探针驱动（只记录，不改任何东西）
 *
 * 目的：搞清 npgg 到底怎么扫我们。
 *   1) ObRegisterCallbacks 挂在 PsProcessType 上，记录「谁在打开目标进程的句柄、要什么权限」
 *      —— 用来判断是不是跨进程扫描。
 *   2) PsSetLoadImageNotifyRoutine，记录 npgg / npsc / GameMon 的加载时刻
 *      —— 用来和「被检测」的时刻对齐。
 *
 * 设计原则：**不做任何 hook、不摘链、不改内核结构**，所以不碰 PatchGuard，
 * 最坏情况是驱动卸载/加载失败，不会把系统搞蓝。
 *
 * 用户态接口：
 *   \\.\SSJJProbe
 *   IOCTL_SET_TARGET (0x800)  in: ULONG pid        设置要监视的目标进程
 *   IOCTL_GET_LOG    (0x801)  out: PROBE_LOG       取日志（读完清空）
 *
 * 日志结构见 PROBE_LOG / PROBE_ENTRY。
 */

#include <ntddk.h>

/* 内核头里不一定带这几个用户态的进程权限位，自己补上 */
#ifndef PROCESS_VM_OPERATION
#define PROCESS_VM_OPERATION 0x0008
#endif
#ifndef PROCESS_VM_READ
#define PROCESS_VM_READ      0x0010
#endif
#ifndef PROCESS_VM_WRITE
#define PROCESS_VM_WRITE     0x0020
#endif

#define PROBE_DEVICE_NAME   L"\\Device\\SSJJProbe"
#define PROBE_SYMLINK_NAME  L"\\??\\SSJJProbe"

#define IOCTL_SET_TARGET CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IOCTL_GET_LOG    CTL_CODE(FILE_DEVICE_UNKNOWN, 0x801, METHOD_BUFFERED, FILE_ANY_ACCESS)

#define PROBE_MAX_ENTRIES 512

typedef enum _PROBE_KIND {
    ProbeKindHandleOpen = 1,
    ProbeKindImageLoad  = 2
} PROBE_KIND;

typedef struct _PROBE_ENTRY {
    LARGE_INTEGER Time;
    ULONG Kind;          /* PROBE_KIND */
    ULONG OwnerPid;      /* 谁在打开 / 谁在加载 */
    ULONG TargetPid;     /* 被打开的目标进程（ImageLoad 时为 0） */
    ULONG Access;        /* 请求的权限掩码（ImageLoad 时为 0） */
    WCHAR Image[64];     /* ImageLoad 时的模块名 */
} PROBE_ENTRY, *PPROBE_ENTRY;

typedef struct _PROBE_LOG {
    ULONG Count;
    PROBE_ENTRY Entries[PROBE_MAX_ENTRIES];
} PROBE_LOG, *PPROBE_LOG;

static PVOID            g_ObHandle = NULL;
static ULONG            g_TargetPid = 0;
static KSPIN_LOCK       g_Lock;
static PROBE_LOG        g_Log;
static PVOID            g_LoadImageCookie = NULL;

static VOID ProbePush(ULONG kind, ULONG owner, ULONG target, ULONG access, PCUNICODE_STRING image)
{
    KIRQL irql;
    KeAcquireSpinLock(&g_Lock, &irql);
    if (g_Log.Count < PROBE_MAX_ENTRIES) {
        PPROBE_ENTRY e = &g_Log.Entries[g_Log.Count++];
        KeQuerySystemTime(&e->Time);
        e->Kind = kind;
        e->OwnerPid = owner;
        e->TargetPid = target;
        e->Access = access;
        if (image && image->Buffer && image->Length) {
            ULONG chars = image->Length / sizeof(WCHAR);
            if (chars > 63) chars = 63;
            RtlCopyMemory(e->Image, image->Buffer, chars * sizeof(WCHAR));
            e->Image[chars] = 0;
        } else {
            e->Image[0] = 0;
        }
    }
    KeReleaseSpinLock(&g_Lock, irql);
}

/* ---- 1) 句柄打开回调：只记录，不拦 ---- */
static OB_PREOP_CALLBACK_STATUS ProbePreOperation(
    PVOID RegistrationContext, POB_PRE_OPERATION_INFORMATION Info)
{
    UNREFERENCED_PARAMETER(RegistrationContext);

    if (Info->ObjectType != *PsProcessType) goto done;
    if (!g_TargetPid) goto done;

    {
        PEPROCESS proc = (PEPROCESS)Info->Object;
        ULONG targetPid = (ULONG)(ULONG_PTR)PsGetProcessId(proc);
        if (targetPid != g_TargetPid) goto done;

        /* 只记「会读到内存」的请求，避免刷屏 */
        ACCESS_MASK want = 0;
        if (Info->Operation == OB_OPERATION_HANDLE_CREATE) {
            want = Info->Parameters->CreateHandleInformation.DesiredAccess;
        } else if (Info->Operation == OB_OPERATION_HANDLE_DUPLICATE) {
            want = Info->Parameters->DuplicateHandleInformation.DesiredAccess;
        }
        if (want & (PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION)) {
            ProbePush(ProbeKindHandleOpen, (ULONG)(ULONG_PTR)PsGetCurrentProcessId(),
                      targetPid, (ULONG)want, NULL);
        }
    }

done:
    /* 永远不修改权限：我们只是观察者 */
    return OB_PREOP_SUCCESS;
}

/* ---- 2) 模块加载回调：只记录可疑模块 ---- */
static VOID ProbeLoadImage(PUNICODE_STRING FullImageName, HANDLE ProcessId, PIMAGE_INFO ImageInfo)
{
    UNREFERENCED_PARAMETER(ImageInfo);
    if (!FullImageName || !FullImageName->Buffer) return;

    /* 只记我们关心的名字，别刷爆缓冲 */
    if (wcsstr(FullImageName->Buffer, L"npggNT") ||
        wcsstr(FullImageName->Buffer, L"npsc") ||
        wcsstr(FullImageName->Buffer, L"GameMon") ||
        wcsstr(FullImageName->Buffer, L".des") ||
        wcsstr(FullImageName->Buffer, L"ACE") ||
        wcsstr(FullImageName->Buffer, L"Ace"))
    {
        PCUNICODE_STRING name = FullImageName;
        UNICODE_STRING tail = *FullImageName;
        /* 只取文件名部分 */
        for (ULONG i = FullImageName->Length / sizeof(WCHAR); i > 0; --i) {
            if (FullImageName->Buffer[i - 1] == L'\\') {
                tail.Buffer = &FullImageName->Buffer[i];
                tail.Length = FullImageName->Length - (USHORT)(i * sizeof(WCHAR));
                tail.MaximumLength = tail.Length;
                break;
            }
        }
        ProbePush(ProbeKindImageLoad, (ULONG)(ULONG_PTR)ProcessId, 0, 0, name == NULL ? NULL : &tail);
    }
}

/* ---- 分发 ---- */
static NTSTATUS ProbeDispatch(PDEVICE_OBJECT DeviceObject, PIRP Irp)
{
    PIO_STACK_LOCATION stack = IoGetCurrentIrpStackLocation(Irp);
    NTSTATUS status = STATUS_INVALID_DEVICE_REQUEST;
    ULONG info = 0;

    switch (stack->Parameters.DeviceIoControl.IoControlCode) {
    case IOCTL_SET_TARGET:
        if (stack->Parameters.DeviceIoControl.InputBufferLength >= sizeof(ULONG)) {
            g_TargetPid = *(PULONG)Irp->AssociatedIrp.SystemBuffer;
            status = STATUS_SUCCESS;
            info = sizeof(ULONG);
        } else {
            status = STATUS_BUFFER_TOO_SMALL;
        }
        break;

    case IOCTL_GET_LOG:
        if (stack->Parameters.DeviceIoControl.OutputBufferLength >= sizeof(ULONG)) {
            ULONG want = stack->Parameters.DeviceIoControl.OutputBufferLength;
            ULONG total = FIELD_OFFSET(PROBE_LOG, Entries) + g_Log.Count * sizeof(PROBE_ENTRY);
            if (want < total) total = FIELD_OFFSET(PROBE_LOG, Entries);
            *(PULONG)Irp->AssociatedIrp.SystemBuffer = g_Log.Count;
            if (want >= FIELD_OFFSET(PROBE_LOG, Entries) + g_Log.Count * sizeof(PROBE_ENTRY)) {
                RtlCopyMemory(Irp->AssociatedIrp.SystemBuffer, &g_Log, total);
                info = total;
                KIRQL irql;
                KeAcquireSpinLock(&g_Lock, &irql);
                g_Log.Count = 0;
                KeReleaseSpinLock(&g_Lock, irql);
            } else {
                info = sizeof(ULONG);
            }
            status = STATUS_SUCCESS;
        } else {
            status = STATUS_BUFFER_TOO_SMALL;
        }
        break;

    default:
        break;
    }

    Irp->IoStatus.Status = status;
    Irp->IoStatus.Information = info;
    IoCompleteRequest(Irp, IO_NO_INCREMENT);
    return status;
}

static VOID ProbeUnload(PDRIVER_OBJECT DriverObject)
{
    UNICODE_STRING symlink = RTL_CONSTANT_STRING(PROBE_SYMLINK_NAME);

    if (g_LoadImageCookie) {
        PsRemoveLoadImageNotifyRoutine(ProbeLoadImage);
        g_LoadImageCookie = NULL;
    }
    if (g_ObHandle) {
        ObUnRegisterCallbacks(g_ObHandle);
        g_ObHandle = NULL;
    }
    IoDeleteSymbolicLink(&symlink);
    if (DriverObject->DeviceObject) {
        IoDeleteDevice(DriverObject->DeviceObject);
    }
    DbgPrint("[SSJJProbe] unloaded\n");
}

NTSTATUS DriverEntry(PDRIVER_OBJECT DriverObject, PUNICODE_STRING RegistryPath)
{
    UNICODE_STRING devName = RTL_CONSTANT_STRING(PROBE_DEVICE_NAME);
    UNICODE_STRING symName = RTL_CONSTANT_STRING(PROBE_SYMLINK_NAME);
    PDEVICE_OBJECT device = NULL;
    NTSTATUS status;
    OB_CALLBACK_REGISTRATION reg = {0};
    OB_OPERATION_REGISTRATION op[1] = {0};
    UNICODE_STRING altitude = RTL_CONSTANT_STRING(L"321000");

    UNREFERENCED_PARAMETER(RegistryPath);

    KeInitializeSpinLock(&g_Lock);
    RtlZeroMemory(&g_Log, sizeof(g_Log));

    status = IoCreateDevice(DriverObject, 0, &devName, FILE_DEVICE_UNKNOWN,
                            FILE_DEVICE_SECURE_OPEN, FALSE, &device);
    if (!NT_SUCCESS(status)) return status;

    status = IoCreateSymbolicLink(&symName, &devName);
    if (!NT_SUCCESS(status)) {
        IoDeleteDevice(device);
        return status;
    }

    DriverObject->MajorFunction[IRP_MJ_CREATE] = ProbeDispatch;
    DriverObject->MajorFunction[IRP_MJ_CLOSE] = ProbeDispatch;
    DriverObject->MajorFunction[IRP_MJ_DEVICE_CONTROL] = ProbeDispatch;
    DriverObject->DriverUnload = ProbeUnload;

    op[0].ObjectType = PsProcessType;
    op[0].Operations = OB_OPERATION_HANDLE_CREATE | OB_OPERATION_HANDLE_DUPLICATE;
    op[0].PreOperation = ProbePreOperation;
    op[0].PostOperation = NULL;

    reg.Version = OB_FLT_REGISTRATION_VERSION;
    reg.OperationRegistrationCount = 1;
    reg.OperationRegistration = op;
    reg.RegistrationContext = NULL;
    reg.Altitude = altitude;

    status = ObRegisterCallbacks(&reg, &g_ObHandle);
    if (!NT_SUCCESS(status)) {
        DbgPrint("[SSJJProbe] ObRegisterCallbacks 失败 0x%X（可能已被占用或杀软拦截）\n", status);
        g_ObHandle = NULL;
    }

    status = PsSetLoadImageNotifyRoutine(ProbeLoadImage);
    if (!NT_SUCCESS(status)) {
        DbgPrint("[SSJJProbe] PsSetLoadImageNotifyRoutine 失败 0x%X\n", status);
    } else {
        g_LoadImageCookie = (PVOID)1;
    }

    DbgPrint("[SSJJProbe] loaded, Ob=%p\n", g_ObHandle);
    return STATUS_SUCCESS;
}
