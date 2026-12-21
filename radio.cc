// Input: seed, payload bytes; then one row per transmission: time, sender, receiver, sequence, sender xyz, receiver xyz.
#include <ns3/core-module.h>
#include <ns3/network-module.h>
#include <ns3/mobility-module.h>
#include <ns3/wifi-module.h>
#include <iostream>
using namespace ns3;
static bool arrived(Ptr<NetDevice> d,Ptr<const Packet> p,uint16_t protocol,const Address& a) {
  if(protocol!=0x88b5)return false;
  uint8_t b[4];p->CopyData(b,4);
  std::cout<<(b[0]*16777216u+b[1]*65536u+b[2]*256u+b[3])<<" "<<Simulator::Now().GetMicroSeconds()<<"\n";
  return true;
}
int main(){
 unsigned seed,size;
 if(!(std::cin>>seed>>size))return 2;
 RngSeedManager::SetSeed(seed);
 NodeContainer nodes;nodes.Create(3);
 MobilityHelper m;m.SetMobilityModel("ns3::ConstantPositionMobilityModel");m.Install(nodes);
 YansWifiChannelHelper ch=YansWifiChannelHelper::Default();
 YansWifiPhyHelper phy;phy.SetChannel(ch.Create());
 WifiHelper wifi;wifi.SetStandard(WIFI_STANDARD_80211g);
 wifi.SetRemoteStationManager("ns3::ConstantRateWifiManager","DataMode",StringValue("ErpOfdmRate6Mbps"),"ControlMode",StringValue("ErpOfdmRate6Mbps"));
 WifiMacHelper mac;mac.SetType("ns3::AdhocWifiMac");
 auto devices=wifi.Install(phy,mac,nodes);
 for(unsigned i=0;i<3;i++) devices.Get(i)->SetReceiveCallback(MakeCallback(&arrived));
 double t;unsigned a,b,k;Vector x,y;
 while(std::cin>>t>>a>>b>>k>>x.x>>x.y>>x.z>>y.x>>y.y>>y.z){
  Simulator::Schedule(Seconds(t),[=](){
   nodes.Get(a)->GetObject<MobilityModel>()->SetPosition(x);
   nodes.Get(b)->GetObject<MobilityModel>()->SetPosition(y);
   std::vector<uint8_t> buf(size);for(int j=0;j<4;j++)buf[j]=k>>(24-8*j);
   devices.Get(a)->Send(Create<Packet>(buf.data(),size),devices.Get(b)->GetAddress(),0x88b5);
  });
 }
 Simulator::Stop(Seconds(t+1));Simulator::Run();Simulator::Destroy();
}
