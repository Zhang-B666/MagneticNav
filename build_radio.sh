set -eu
mkdir -p "$HOME/aeromag-ns3"
cp radio.cc "$HOME/aeromag-ns3/"
cd "$HOME/aeromag-ns3"
if ! test -f usr/include/ns3/wifi-module.h; then
  if ! test -e libns3-dev*.deb; then apt download libns3-dev libns3.41t64 libgsl27 libgslcblas0; fi
  for f in *.deb; do dpkg-deb -x "$f" .; done
fi
lib="$PWD/usr/lib/x86_64-linux-gnu"
export LD_LIBRARY_PATH="$lib"
g++ -std=c++17 radio.cc -Iusr/include -L"$lib" -Wl,--disable-new-dtags,-rpath,"$lib" -lns3-wifi -lns3-mobility -lns3-network -lns3-core -lns3-propagation -o radio
echo '23 192
1 0 2 99 1 1 30 5 2 40' | ./radio
