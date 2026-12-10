#include <bits/stdc++.h>
using namespace std;
int main(){ios::sync_with_stdio(false);cin.tie(nullptr);int n;if(!(cin>>n))return 0;vector<long long>a(n);for(auto&x:a)cin>>x;sort(a.begin(),a.end());map<long long,int>c;for(auto x:a)c[x]++;long long s=0;for(auto&[k,v]:c)s+=k*v;cout<<s<<"\n";}
