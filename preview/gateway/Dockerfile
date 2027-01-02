FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY nginx.conf /etc/nginx/nginx.conf
COPY ended.html /usr/share/nginx/html/__ended.html
COPY none.html /usr/share/nginx/html/__none.html
EXPOSE 8080
