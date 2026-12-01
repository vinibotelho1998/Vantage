/* Imita o loader do Vulkan: carrega o layer, monta a cadeia de instancia e dispositivo
 * com funcoes falsas e apresenta N quadros. Sem GPU, sem janela, sem driver.
 *
 * uso: harness_loader <layer.so> <quadros> <espera_us>
 * Imprime "pronto" quando termina e fica vivo ate o stdin fechar, para o leitor ver
 * o processo existindo. Sai com 3 se o resultado repassado ao jogo vier alterado. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "vulkan/vulkan_core.h"
#include "vulkan/vk_layer.h"

static void *g_chave_instancia = (void *)0x1000, *g_chave_dispositivo = (void *)0x2000;
static void **g_instancia, **g_dispositivo, **g_fisico, **g_fila;
static int g_present_chamados = 0;

static VkResult fake_criar_instancia(const VkInstanceCreateInfo *i, const VkAllocationCallbacks *a, VkInstance *o) {
    (void)i; (void)a; *o = (VkInstance)g_instancia; return VK_SUCCESS;
}
static VkResult fake_criar_dispositivo(VkPhysicalDevice p, const VkDeviceCreateInfo *i, const VkAllocationCallbacks *a, VkDevice *o) {
    (void)p; (void)i; (void)a; *o = (VkDevice)g_dispositivo; return VK_SUCCESS;
}
static VkResult fake_present(VkQueue q, const VkPresentInfoKHR *i) {
    (void)q; (void)i; g_present_chamados++; return VK_SUBOPTIMAL_KHR;   /* valor reconhecivel */
}
static void fake_destruir_dispositivo(VkDevice d, const VkAllocationCallbacks *a) { (void)d; (void)a; }

static PFN_vkVoidFunction fake_gdpa(VkDevice d, const char *nome) {
    (void)d;
    if (!strcmp(nome, "vkQueuePresentKHR")) return (PFN_vkVoidFunction)fake_present;
    if (!strcmp(nome, "vkDestroyDevice")) return (PFN_vkVoidFunction)fake_destruir_dispositivo;
    return NULL;
}
static PFN_vkVoidFunction fake_gipa(VkInstance i, const char *nome) {
    (void)i;
    if (!strcmp(nome, "vkCreateInstance")) return (PFN_vkVoidFunction)fake_criar_instancia;
    if (!strcmp(nome, "vkCreateDevice")) return (PFN_vkVoidFunction)fake_criar_dispositivo;
    return NULL;
}

int main(int argc, char **argv) {
    if (argc < 4) return 2;
    void *lib = dlopen(argv[1], RTLD_NOW);
    if (!lib) { fprintf(stderr, "dlopen: %s\n", dlerror()); return 2; }
    int quadros = atoi(argv[2]);
    useconds_t espera = (useconds_t)atoi(argv[3]);

    PFN_vkNegotiateLoaderLayerInterfaceVersion negociar =
        (PFN_vkNegotiateLoaderLayerInterfaceVersion)dlsym(lib, "vkNegotiateLoaderLayerInterfaceVersion");
    if (!negociar) { fprintf(stderr, "sem negociacao\n"); return 2; }
    VkNegotiateLayerInterface neg = {.sType = LAYER_NEGOTIATE_INTERFACE_STRUCT, .loaderLayerInterfaceVersion = 2};
    if (negociar(&neg) != VK_SUCCESS || !neg.pfnGetInstanceProcAddr) return 2;

    g_instancia = calloc(2, sizeof(void *)); g_instancia[0] = g_chave_instancia;
    g_fisico = calloc(2, sizeof(void *));    g_fisico[0] = g_chave_instancia;      /* mesma chave da instancia */
    g_dispositivo = calloc(2, sizeof(void *)); g_dispositivo[0] = g_chave_dispositivo;
    g_fila = calloc(2, sizeof(void *));      g_fila[0] = g_chave_dispositivo;      /* a fila herda a do dispositivo */

    VkLayerInstanceLink ilink = {.pNext = NULL, .pfnNextGetInstanceProcAddr = fake_gipa};
    VkLayerInstanceCreateInfo ichain = {.sType = VK_STRUCTURE_TYPE_LOADER_INSTANCE_CREATE_INFO,
                                        .function = VK_LAYER_LINK_INFO, .u.pLayerInfo = &ilink};
    VkInstanceCreateInfo ici = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pNext = &ichain};
    PFN_vkCreateInstance criar_i = (PFN_vkCreateInstance)neg.pfnGetInstanceProcAddr(VK_NULL_HANDLE, "vkCreateInstance");
    VkInstance inst;
    if (!criar_i || criar_i(&ici, NULL, &inst) != VK_SUCCESS) return 2;

    VkLayerDeviceLink dlink = {.pNext = NULL, .pfnNextGetInstanceProcAddr = fake_gipa, .pfnNextGetDeviceProcAddr = fake_gdpa};
    VkLayerDeviceCreateInfo dchain = {.sType = VK_STRUCTURE_TYPE_LOADER_DEVICE_CREATE_INFO,
                                      .function = VK_LAYER_LINK_INFO, .u.pLayerInfo = &dlink};
    VkDeviceCreateInfo dci = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .pNext = &dchain};
    PFN_vkCreateDevice criar_d = (PFN_vkCreateDevice)neg.pfnGetInstanceProcAddr(inst, "vkCreateDevice");
    VkDevice dev;
    if (!criar_d || criar_d((VkPhysicalDevice)g_fisico, &dci, NULL, &dev) != VK_SUCCESS) return 2;

    PFN_vkQueuePresentKHR present = (PFN_vkQueuePresentKHR)neg.pfnGetDeviceProcAddr(dev, "vkQueuePresentKHR");
    if (!present) return 2;
    VkSwapchainKHR cadeia = (VkSwapchainKHR)(uintptr_t)0xABCD;
    VkPresentInfoKHR info = {.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR, .swapchainCount = 1, .pSwapchains = &cadeia};
    for (int i = 0; i < quadros; i++) {
        if (present((VkQueue)g_fila, &info) != VK_SUBOPTIMAL_KHR) return 3;   /* repasse intacto */
        if (espera) usleep(espera);
    }
    if (g_present_chamados != quadros) return 3;
    puts("pronto"); fflush(stdout);
    char lixo;
    while (read(0, &lixo, 1) > 0) {}
    return 0;
}
