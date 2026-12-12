// Windows.Graphics.Capture -> D3D11 atlas -> one staging readback for the Python renderer.
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <array>
#include <memory>
#include <mutex>
#include <cstring>

using namespace winrt;
using namespace winrt::Windows::Graphics::Capture;
using namespace winrt::Windows::Graphics::DirectX;
using namespace winrt::Windows::Graphics::DirectX::Direct3D11;
using ::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess;
constexpr int W=2560, H=1440;

struct Slot {
    GraphicsCaptureItem item{nullptr};
    Direct3D11CaptureFramePool pool{nullptr};
    GraphicsCaptureSession session{nullptr};
    event_token token{};
    com_ptr<ID3D11Texture2D> image;
    com_ptr<ID3D11ShaderResourceView> srv;
    int width=0, height=0;
    bool closed=false;
};
struct Capture {
    std::mutex mutex;
    com_ptr<ID3D11Device> device;
    com_ptr<ID3D11DeviceContext> context;
    IDirect3DDevice runtime{nullptr};
    com_ptr<ID3D11Texture2D> atlas, staging;
    com_ptr<ID3D11RenderTargetView> rtv;
    com_ptr<ID3D11VertexShader> vs;
    com_ptr<ID3D11PixelShader> ps;
    com_ptr<ID3D11SamplerState> sampler;
    std::array<std::shared_ptr<Slot>,3> slots;
    bool dirty=true;
    Capture() {
        check_hresult(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                       nullptr,0,D3D11_SDK_VERSION,device.put(),nullptr,context.put()));
        com_ptr<IInspectable> inspect;
        check_hresult(CreateDirect3D11DeviceFromDXGIDevice(device.as<IDXGIDevice>().get(),inspect.put()));
        runtime=inspect.as<IDirect3DDevice>();
        D3D11_TEXTURE2D_DESC td{};
        td.Width=W;td.Height=H;td.MipLevels=td.ArraySize=1;td.Format=DXGI_FORMAT_B8G8R8A8_UNORM;
        td.SampleDesc.Count=1;td.BindFlags=D3D11_BIND_RENDER_TARGET;
        check_hresult(device->CreateTexture2D(&td,nullptr,atlas.put()));
        check_hresult(device->CreateRenderTargetView(atlas.get(),nullptr,rtv.put()));
        td.BindFlags=0;td.Usage=D3D11_USAGE_STAGING;td.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        check_hresult(device->CreateTexture2D(&td,nullptr,staging.put()));
        const char* shader=R"(
            struct V {float4 p:SV_Position;float2 uv:TEXCOORD;};
            V vert(uint id:SV_VertexID) {V o;float2 u=float2((id<<1)&2,id&2);o.p=float4(u*float2(2,-2)+float2(-1,1),0,1);o.uv=u;return o;}
            Texture2D image:register(t0);SamplerState linearSampler:register(s0);
            float4 pixel(V i):SV_Target {return image.Sample(linearSampler,i.uv);}
        )";
        com_ptr<ID3DBlob> vb,pb,errors;
        check_hresult(D3DCompile(shader,strlen(shader),nullptr,nullptr,nullptr,"vert","vs_5_0",0,0,vb.put(),errors.put()));
        errors=nullptr;
        check_hresult(D3DCompile(shader,strlen(shader),nullptr,nullptr,nullptr,"pixel","ps_5_0",0,0,pb.put(),errors.put()));
        check_hresult(device->CreateVertexShader(vb->GetBufferPointer(),vb->GetBufferSize(),nullptr,vs.put()));
        check_hresult(device->CreatePixelShader(pb->GetBufferPointer(),pb->GetBufferSize(),nullptr,ps.put()));
        D3D11_SAMPLER_DESC sd{};sd.Filter=D3D11_FILTER_MIN_MAG_MIP_LINEAR;
        sd.AddressU=sd.AddressV=sd.AddressW=D3D11_TEXTURE_ADDRESS_CLAMP;sd.MaxLOD=D3D11_FLOAT32_MAX;
        check_hresult(device->CreateSamplerState(&sd,sampler.put()));
    }
};
using Handle=std::shared_ptr<Capture>;

static void stop_slot(std::shared_ptr<Slot> s) {
    if(!s)return;
    // Close outside Capture::mutex: callbacks may be waiting for that mutex.
    try {if(s->pool)s->pool.FrameArrived(s->token); if(s->session)s->session.Close();if(s->pool)s->pool.Close();}catch(...){}
}
extern "C" __declspec(dllexport) void* t8_create() {
    try {init_apartment(apartment_type::multi_threaded);return new Handle(std::make_shared<Capture>());}catch(...){return nullptr;}
}
extern "C" __declspec(dllexport) int t8_set(void* handle,int index,void* window) {
    if(!handle||index<0||index>2)return -1;
    auto cap=*static_cast<Handle*>(handle);
    std::shared_ptr<Slot> old;
    {std::lock_guard lock(cap->mutex);old=cap->slots[index];if(old)old->closed=true;cap->slots[index]=nullptr;cap->dirty=true;}
    stop_slot(old);
    if(!window)return 0;
    try {
        auto s=std::make_shared<Slot>();
        auto factory=get_activation_factory<GraphicsCaptureItem,IGraphicsCaptureItemInterop>();
        check_hresult(factory->CreateForWindow(static_cast<HWND>(window),guid_of<GraphicsCaptureItem>(),put_abi(s->item)));
        auto size=s->item.Size();
        s->pool=Direct3D11CaptureFramePool::CreateFreeThreaded(cap->runtime,DirectXPixelFormat::B8G8R8A8UIntNormalized,2,size);
        std::weak_ptr<Capture> weakCap=cap;
        std::weak_ptr<Slot> weakSlot=s;
        s->token=s->pool.FrameArrived([weakCap,weakSlot](auto const& pool,auto const&) {
            auto c=weakCap.lock();auto s=weakSlot.lock();if(!c||!s)return;
            try {
                auto frame=pool.TryGetNextFrame();if(!frame)return;
                auto size=frame.ContentSize();if(size.Width<=0||size.Height<=0)return;
                auto access=frame.Surface().template as<IDirect3DDxgiInterfaceAccess>();
                com_ptr<ID3D11Texture2D> source;
                check_hresult(access->GetInterface(__uuidof(ID3D11Texture2D),source.put_void()));
                D3D11_TEXTURE2D_DESC td{};source->GetDesc(&td);
                bool resize=false;
                {
                    std::lock_guard lock(c->mutex);if(s->closed)return;
                    D3D11_TEXTURE2D_DESC existing{};if(s->image)s->image->GetDesc(&existing);
                    if(!s->image||existing.Width!=td.Width||existing.Height!=td.Height) {
                        td.BindFlags=D3D11_BIND_SHADER_RESOURCE;td.Usage=D3D11_USAGE_DEFAULT;td.CPUAccessFlags=0;td.MiscFlags=0;
                        s->srv=nullptr;s->image=nullptr;
                        check_hresult(c->device->CreateTexture2D(&td,nullptr,s->image.put()));
                        check_hresult(c->device->CreateShaderResourceView(s->image.get(),nullptr,s->srv.put()));
                    }
                    c->context->CopyResource(s->image.get(),source.get());
                    resize=s->width!=size.Width||s->height!=size.Height;
                    s->width=size.Width;s->height=size.Height;c->dirty=true;
                }
                frame.Close();
                if(resize)pool.Recreate(c->runtime,DirectXPixelFormat::B8G8R8A8UIntNormalized,2,size);
            }catch(...){}
        });
        s->session=s->pool.CreateCaptureSession(s->item);
        {std::lock_guard lock(cap->mutex);cap->slots[index]=s;}
        s->session.StartCapture();return 0;
    }catch(...){return -1;}
}
extern "C" __declspec(dllexport) int t8_read(void* handle,void* dest,int capacity,int* sizes) {
    if(!handle||capacity<W*H*4||!dest||!sizes)return -1;
    try {
        auto c=*static_cast<Handle*>(handle);std::lock_guard lock(c->mutex);
        if(!c->dirty)return 0;
        float black[4]={.01f,.015f,.02f,1};c->context->ClearRenderTargetView(c->rtv.get(),black);
        auto rtv=c->rtv.get();c->context->OMSetRenderTargets(1,&rtv,nullptr);
        c->context->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        c->context->VSSetShader(c->vs.get(),nullptr,0);c->context->PSSetShader(c->ps.get(),nullptr,0);
        auto sampler=c->sampler.get();c->context->PSSetSamplers(0,1,&sampler);
        for(int i=0;i<3;i++) {
            auto s=c->slots[i];sizes[2*i]=s?s->width:0;sizes[2*i+1]=s?s->height:0;
            if(!s||!s->srv)continue;
            D3D11_VIEWPORT vp{};vp.TopLeftX=float((i%2)*1280);vp.TopLeftY=float((i/2)*720);
            vp.Width=1280;vp.Height=720;vp.MaxDepth=1;
            c->context->RSSetViewports(1,&vp);
            auto srv=s->srv.get();c->context->PSSetShaderResources(0,1,&srv);c->context->Draw(3,0);
        }
        ID3D11ShaderResourceView* nullSrv=nullptr;c->context->PSSetShaderResources(0,1,&nullSrv);
        c->context->CopyResource(c->staging.get(),c->atlas.get());
        D3D11_MAPPED_SUBRESOURCE mapped{};
        check_hresult(c->context->Map(c->staging.get(),0,D3D11_MAP_READ,0,&mapped));
        for(int y=0;y<H;y++)memcpy(static_cast<char*>(dest)+y*W*4,static_cast<char*>(mapped.pData)+y*mapped.RowPitch,W*4);
        c->context->Unmap(c->staging.get(),0);c->dirty=false;return 1;
    }catch(...){return -1;}
}
extern "C" __declspec(dllexport) void t8_destroy(void* handle) {
    if(!handle)return;
    for(int i=0;i<3;i++)t8_set(handle,i,nullptr);
    delete static_cast<Handle*>(handle);
    uninit_apartment();
}
