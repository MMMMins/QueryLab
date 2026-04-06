CREATE DATABASE IF NOT EXISTS querylab_fastapi
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS querylab_spring
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

GRANT ALL PRIVILEGES ON querylab_fastapi.* TO 'querylab'@'%';
GRANT ALL PRIVILEGES ON querylab_spring.* TO 'querylab'@'%';
FLUSH PRIVILEGES;
