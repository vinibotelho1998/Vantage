/*
 * Layer Vulkan do Vantage: registra o instante de cada apresentacao de quadro.
 *
 * E' o que o PresentMon faz no Windows, so' que pelo caminho que existe no Linux.
 * O layer e' implicito (vale pra todo processo Vulkan, inclusive Proton/DXVK) e so'
 * grava enquanto o Vantage estiver aberto: ele existe quando o arquivo "ativo" esta'
 * na pasta de captura. Sem o Vantage, cada processo paga uma checagem de arquivo a
 * cada 512 quadros e mais nada.
 *
 * A pasta e' /dev/shm/vantage-frames-<uid>: o contêiner do Steam compartilha /dev/shm
 * com o sistema, mas nao o resto de /run/user. VANTAGE_FRAMES_DIR a troca (testes).
 * Cada processo grava um anel de (instante, swapchain) em
 *   <pasta>/<pid>-<namespace>-<inicio>.frames
 * e o Vantage le' por mmap. Namespace e início identificam o processo no host.
 * Nenhuma chamada do jogo e' alterada: o layer so' repassa.
 *
 * Dependencias de proposito minimas (nada de strtol, printf, libstdc++): a copia que
 * roda dentro do contêiner do Steam usa a glibc de la', mais antiga que a do sistema.
 */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "vulkan/vulkan_core.h"
#include "vulkan/vk_layer.h"

#define VANTAGE_MAGIC "VNTGFPS1"
#define VANTAGE_CAPACIDADE 16384u      /* quadros guardados; ~2 min a 144 fps */
#define VANTAGE_CHECA_A_CADA 512u

typedef struct {
    uint64_t instante_ns;              /* CLOCK_MONOTONIC */
    uint64_t swapchain;
} Registro;

typedef struct {
    char magic[8];
    uint32_t versao;
    uint32_t pid;
    uint32_t capacidade;
    uint32_t namespace_pid;
    _Atomic uint64_t cabeca;           /* total de quadros ja' escritos */
    uint64_t inicio;                    /* /proc/self/stat, campo starttime */
    char nome[24];                     /* /proc/self/comm */
} Cabecalho;

_Static_assert(sizeof(Cabecalho) == 64, "cabeçalho incompatível com o leitor");

typedef struct {
    Cabecalho cab;
    Registro anel[VANTAGE_CAPACIDADE];
} Arquivo;

static Arquivo *g_arquivo = NULL;
static _Atomic int g_ativo = 0;
static _Atomic uint32_t g_contador = 0;
static pthread_mutex_t g_trava = PTHREAD_MUTEX_INITIALIZER;

/* ---------- gravacao ---------- */

static char *escrever_numero(char *dst, uint64_t v);

static int pasta_runtime(char *saida, size_t tam) {
    const char *forcada = getenv("VANTAGE_FRAMES_DIR");
    if (forcada && *forcada) {
        size_t n = strlen(forcada);
        if (n + 56 >= tam) return 0;
        memcpy(saida, forcada, n + 1);
        return 1;
    }
    const char *prefixo = "/dev/shm/vantage-frames-";
    size_t n = strlen(prefixo);
    if (n + 56 >= tam) return 0;
    memcpy(saida, prefixo, n);
    escrever_numero(saida + n, (unsigned long)getuid());
    return 1;
}

static int vantage_aberto(void) {
    char caminho[512];
    if (!pasta_runtime(caminho, sizeof caminho)) return 0;
    strcat(caminho, "/ativo");
    return access(caminho, F_OK) == 0;
}

static char *escrever_numero(char *dst, uint64_t v) {
    char tmp[24];
    int n = 0;
    do { tmp[n++] = (char)('0' + v % 10); v /= 10; } while (v);
    while (n) *dst++ = tmp[--n];
    *dst = 0;
    return dst;
}

static uint64_t inicio_do_processo(void) {
    char buffer[4096];
    int fd = open("/proc/self/stat", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n = read(fd, buffer, sizeof buffer - 1);
    close(fd);
    if (n <= 0) return 0;
    buffer[n] = 0;
    char *field = strrchr(buffer, ')');
    if (!field) return 0;
    for (int index = 3; index <= 22; ++index) {
        field = strchr(field, ' ');
        if (!field) return 0;
        ++field;
    }
    uint64_t ticks = 0;
    while (*field >= '0' && *field <= '9') {
        ticks = ticks * 10 + (uint64_t)(*field++ - '0');
    }
    return ticks;
}

static void abrir_arquivo(void) {
    char caminho[512];
    if (!pasta_runtime(caminho, sizeof caminho)) return;
    size_t n = strlen(caminho);
    caminho[n++] = '/';
    uint32_t pid = (uint32_t)getpid();
    struct stat ns;
    uint32_t namespace_pid = stat("/proc/self/ns/pid", &ns) == 0 ? (uint32_t)ns.st_ino : 0;
    uint64_t inicio = inicio_do_processo();
    char *sufixo = escrever_numero(caminho + n, pid);
    *sufixo++ = '-';
    sufixo = escrever_numero(sufixo, namespace_pid);
    *sufixo++ = '-';
    sufixo = escrever_numero(sufixo, inicio);
    strcpy(sufixo, ".frames");

    int fd = open(caminho, O_RDWR | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd < 0) return;
    if (ftruncate(fd, (off_t)sizeof(Arquivo)) != 0) { close(fd); return; }
    void *mem = mmap(NULL, sizeof(Arquivo), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (mem == MAP_FAILED) return;

    Arquivo *a = (Arquivo *)mem;
    memcpy(a->cab.magic, VANTAGE_MAGIC, 8);
    a->cab.versao = 2;
    a->cab.pid = pid;
    a->cab.capacidade = VANTAGE_CAPACIDADE;
    a->cab.namespace_pid = namespace_pid;
    a->cab.inicio = inicio;
    int fc = open("/proc/self/comm", O_RDONLY | O_CLOEXEC);
    if (fc >= 0) {
        ssize_t lidos = read(fc, a->cab.nome, sizeof a->cab.nome - 1);
        if (lidos > 0 && a->cab.nome[lidos - 1] == '\n') a->cab.nome[lidos - 1] = 0;
        close(fc);
    }
    g_arquivo = a;
}

static void registrar(uint64_t swapchain) {
    uint32_t c = atomic_fetch_add_explicit(&g_contador, 1, memory_order_relaxed);
    if (c % VANTAGE_CHECA_A_CADA == 0) {
        int aberto = vantage_aberto();
        if (aberto && !g_arquivo) {
            pthread_mutex_lock(&g_trava);
            if (!g_arquivo) abrir_arquivo();
            pthread_mutex_unlock(&g_trava);
        }
        atomic_store_explicit(&g_ativo, aberto && g_arquivo != NULL, memory_order_relaxed);
    }
    if (!atomic_load_explicit(&g_ativo, memory_order_relaxed)) return;

    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    Arquivo *a = g_arquivo;
    /* Quem apresenta quadros e' uma thread so' na pratica; ela escreve o registro e so'
     * entao publica a cabeca nova, e o leitor so' confia em quadros abaixo dela. */
    uint64_t i = atomic_load_explicit(&a->cab.cabeca, memory_order_relaxed);
    Registro *r = &a->anel[i % VANTAGE_CAPACIDADE];
    r->instante_ns = (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
    r->swapchain = swapchain;
    atomic_store_explicit(&a->cab.cabeca, i + 1, memory_order_release);
}

/* ---------- despacho ---------- */

typedef struct Instancia {
    void *chave;
    VkInstance instancia;
    PFN_vkGetInstanceProcAddr proximo_gipa;
    struct Instancia *seguinte;
} Instancia;

typedef struct Dispositivo {
    void *chave;
    PFN_vkGetDeviceProcAddr proximo_gdpa;
    PFN_vkQueuePresentKHR proximo_present;
    PFN_vkDestroyDevice proximo_destroy;
    struct Dispositivo *seguinte;
} Dispositivo;

static Instancia *g_instancias = NULL;
static Dispositivo *g_dispositivos = NULL;
static pthread_mutex_t g_mapas = PTHREAD_MUTEX_INITIALIZER;

static void *chave_de(const void *handle) { return *(void *const *)handle; }

static Instancia *achar_instancia(void *chave) {
    pthread_mutex_lock(&g_mapas);
    Instancia *i = g_instancias;
    while (i && i->chave != chave) i = i->seguinte;
    pthread_mutex_unlock(&g_mapas);
    return i;
}

static Dispositivo *achar_dispositivo(void *chave) {
    pthread_mutex_lock(&g_mapas);
    Dispositivo *d = g_dispositivos;
    while (d && d->chave != chave) d = d->seguinte;
    pthread_mutex_unlock(&g_mapas);
    return d;
}

static VKAPI_ATTR VkResult VKAPI_CALL vantage_QueuePresentKHR(VkQueue fila, const VkPresentInfoKHR *info) {
    Dispositivo *d = achar_dispositivo(chave_de(fila));
    if (!d || !d->proximo_present) return VK_ERROR_INITIALIZATION_FAILED;
    if (info && info->swapchainCount > 0 && info->pSwapchains)
        registrar((uint64_t)(uintptr_t)info->pSwapchains[0]);
    return d->proximo_present(fila, info);
}

static VKAPI_ATTR VkResult VKAPI_CALL vantage_CreateInstance(
        const VkInstanceCreateInfo *info, const VkAllocationCallbacks *alocador, VkInstance *saida) {
    VkLayerInstanceCreateInfo *cadeia = (VkLayerInstanceCreateInfo *)info->pNext;
    while (cadeia && !(cadeia->sType == VK_STRUCTURE_TYPE_LOADER_INSTANCE_CREATE_INFO
                       && cadeia->function == VK_LAYER_LINK_INFO))
        cadeia = (VkLayerInstanceCreateInfo *)cadeia->pNext;
    if (!cadeia) return VK_ERROR_INITIALIZATION_FAILED;

    PFN_vkGetInstanceProcAddr gipa = cadeia->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    cadeia->u.pLayerInfo = cadeia->u.pLayerInfo->pNext;
    PFN_vkCreateInstance criar = (PFN_vkCreateInstance)gipa(VK_NULL_HANDLE, "vkCreateInstance");
    if (!criar) return VK_ERROR_INITIALIZATION_FAILED;
    VkResult r = criar(info, alocador, saida);
    if (r != VK_SUCCESS) return r;

    Instancia *n = (Instancia *)calloc(1, sizeof *n);
    if (!n) return r;
    n->chave = chave_de(*saida);
    n->instancia = *saida;
    n->proximo_gipa = gipa;
    pthread_mutex_lock(&g_mapas);
    n->seguinte = g_instancias;
    g_instancias = n;
    pthread_mutex_unlock(&g_mapas);
    return r;
}

static VKAPI_ATTR void VKAPI_CALL vantage_DestroyInstance(VkInstance inst, const VkAllocationCallbacks *alocador) {
    void *chave = chave_de(inst);
    Instancia *i = achar_instancia(chave);
    PFN_vkDestroyInstance proximo = i ? (PFN_vkDestroyInstance)i->proximo_gipa(inst, "vkDestroyInstance") : NULL;
    pthread_mutex_lock(&g_mapas);
    for (Instancia **p = &g_instancias; *p; p = &(*p)->seguinte)
        if ((*p)->chave == chave) { Instancia *t = *p; *p = t->seguinte; free(t); break; }
    pthread_mutex_unlock(&g_mapas);
    if (proximo) proximo(inst, alocador);
}

static VKAPI_ATTR VkResult VKAPI_CALL vantage_CreateDevice(
        VkPhysicalDevice fisico, const VkDeviceCreateInfo *info,
        const VkAllocationCallbacks *alocador, VkDevice *saida) {
    VkLayerDeviceCreateInfo *cadeia = (VkLayerDeviceCreateInfo *)info->pNext;
    while (cadeia && !(cadeia->sType == VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO
                       && cadeia->function == VK_LAYER_LINK_INFO))
        cadeia = (VkLayerDeviceCreateInfo *)cadeia->pNext;
    if (!cadeia) return VK_ERROR_INITIALIZATION_FAILED;

    Instancia *inst = achar_instancia(chave_de(fisico));
    PFN_vkGetInstanceProcAddr gipa = cadeia->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    PFN_vkGetDeviceProcAddr gdpa = cadeia->u.pLayerInfo->pfnNextGetDeviceProcAddr;
    cadeia->u.pLayerInfo = cadeia->u.pLayerInfo->pNext;

    PFN_vkCreateDevice criar = (PFN_vkCreateDevice)gipa(inst ? inst->instancia : VK_NULL_HANDLE, "vkCreateDevice");
    if (!criar) return VK_ERROR_INITIALIZATION_FAILED;
    VkResult r = criar(fisico, info, alocador, saida);
    if (r != VK_SUCCESS) return r;

    Dispositivo *n = (Dispositivo *)calloc(1, sizeof *n);
    if (!n) return r;
    n->chave = chave_de(*saida);
    n->proximo_gdpa = gdpa;
    n->proximo_present = (PFN_vkQueuePresentKHR)gdpa(*saida, "vkQueuePresentKHR");
    n->proximo_destroy = (PFN_vkDestroyDevice)gdpa(*saida, "vkDestroyDevice");
    pthread_mutex_lock(&g_mapas);
    n->seguinte = g_dispositivos;
    g_dispositivos = n;
    pthread_mutex_unlock(&g_mapas);
    return r;
}

static VKAPI_ATTR void VKAPI_CALL vantage_DestroyDevice(VkDevice dev, const VkAllocationCallbacks *alocador) {
    void *chave = chave_de(dev);
    Dispositivo *d = achar_dispositivo(chave);
    PFN_vkDestroyDevice proximo = d ? d->proximo_destroy : NULL;
    pthread_mutex_lock(&g_mapas);
    for (Dispositivo **p = &g_dispositivos; *p; p = &(*p)->seguinte)
        if ((*p)->chave == chave) { Dispositivo *t = *p; *p = t->seguinte; free(t); break; }
    pthread_mutex_unlock(&g_mapas);
    if (proximo) proximo(dev, alocador);
}

VK_LAYER_EXPORT VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vantage_GetDeviceProcAddr(VkDevice dev, const char *nome) {
    if (!strcmp(nome, "vkGetDeviceProcAddr")) return (PFN_vkVoidFunction)vantage_GetDeviceProcAddr;
    if (!strcmp(nome, "vkQueuePresentKHR")) return (PFN_vkVoidFunction)vantage_QueuePresentKHR;
    if (!strcmp(nome, "vkDestroyDevice")) return (PFN_vkVoidFunction)vantage_DestroyDevice;
    Dispositivo *d = achar_dispositivo(chave_de(dev));
    return (d && d->proximo_gdpa) ? d->proximo_gdpa(dev, nome) : NULL;
}

VK_LAYER_EXPORT VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL vantage_GetInstanceProcAddr(VkInstance inst, const char *nome) {
    if (!strcmp(nome, "vkGetInstanceProcAddr")) return (PFN_vkVoidFunction)vantage_GetInstanceProcAddr;
    if (!strcmp(nome, "vkCreateInstance")) return (PFN_vkVoidFunction)vantage_CreateInstance;
    if (!strcmp(nome, "vkDestroyInstance")) return (PFN_vkVoidFunction)vantage_DestroyInstance;
    if (!strcmp(nome, "vkCreateDevice")) return (PFN_vkVoidFunction)vantage_CreateDevice;
    if (!strcmp(nome, "vkGetDeviceProcAddr")) return (PFN_vkVoidFunction)vantage_GetDeviceProcAddr;
    if (!strcmp(nome, "vkQueuePresentKHR")) return (PFN_vkVoidFunction)vantage_QueuePresentKHR;
    if (!inst) return NULL;
    Instancia *i = achar_instancia(chave_de(inst));
    return (i && i->proximo_gipa) ? i->proximo_gipa(inst, nome) : NULL;
}

VK_LAYER_EXPORT VKAPI_ATTR VkResult VKAPI_CALL vkNegotiateLoaderLayerInterfaceVersion(VkNegotiateLayerInterface *v) {
    if (!v || v->sType != LAYER_NEGOTIATE_INTERFACE_STRUCT) return VK_ERROR_INITIALIZATION_FAILED;
    if (v->loaderLayerInterfaceVersion >= 2) {
        v->pfnGetInstanceProcAddr = vantage_GetInstanceProcAddr;
        v->pfnGetDeviceProcAddr = vantage_GetDeviceProcAddr;
        v->pfnGetPhysicalDeviceProcAddr = NULL;
    }
    if (v->loaderLayerInterfaceVersion > 2) v->loaderLayerInterfaceVersion = 2;
    return VK_SUCCESS;
}
